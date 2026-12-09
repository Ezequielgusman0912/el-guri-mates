"""Ruleta navideña para la feria: se entra por QR y cada celular gira una sola vez.

El premio lo sortea el servidor y queda guardado en una cookie firmada del celular, así que no
hace falta base de datos. Se puede saltear con una ventana de incógnito u otro navegador: es un
límite aceptado para la feria.
"""
import json
import math
import random
import secrets
from datetime import datetime
from urllib.parse import quote

from django.conf import settings
from django.core.signing import BadSignature
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

COOKIE_NAME = 'ruleta_navidad'
COOKIE_SALT = 'ruleta-navidad-2026'
COOKIE_MAX_AGE = 60 * 60 * 24 * 90

# weight: chances relativas. El 20% OFF sale 5 de cada 100 giros; el resto, 19 de cada 100.
# El orden es el de las porciones en la rueda (en sentido horario desde arriba).
# El premio se muestra como resumen visual: big (enorme), sub (debajo), extras (etiquetas) y
# cond (una línea de condición; {deadline} se reemplaza por la fecha del giro).
PRIZES = [
    {
        'key': 'arbolito',
        'emoji': '🧉',
        'name': 'Regalo listo para el arbolito',
        'label': ['2x1 en', 'bombillas'],
        'weight': 19,
        'big': '2x1',
        'sub': 'en bombillas',
        'extras': ['+ tarjeta navideña'],
        'cond': 'Llevando cualquier mate',
    },
    {
        'key': 'papa-noel',
        'emoji': '🎅',
        'name': 'La Bolsa de Papá Noel',
        'label': ['$5.000', 'OFF'],
        'weight': 19,
        'big': '$5.000',
        'sub': 'de descuento',
        'extras': [],
        'cond': 'En tu mate o accesorios',
    },
    {
        'key': 'mate-fiestas',
        'emoji': '✨',
        'name': 'El Mate de las Fiestas',
        'label': ['Grabado', 'gratis'],
        'weight': 19,
        'big': 'Grabado',
        'sub': 'gratis en tu mate',
        'extras': ['Nombre', 'Fecha', 'Frase'],
        'cond': '',
    },
    {
        'key': 'sorpresa',
        'emoji': '🎁',
        'name': 'Sorpresa bajo el árbol',
        'label': ['Bombilla', 'o tapa'],
        'weight': 19,
        'big': 'Bombilla o tapa',
        'sub': 'de regalo, vos elegís',
        'extras': ['+ bolsa y moño navideño'],
        'cond': 'Llevando cualquier mate',
    },
    {
        'key': 'campana',
        'emoji': '🔔',
        'name': 'Campana de Descuento',
        'label': ['$4.000 OFF', 'en combo'],
        'weight': 19,
        'big': '$4.000',
        'sub': 'OFF en combo mate + bombilla',
        'extras': [],
        'cond': '⏰ Válido {deadline} a las 23 hs',
    },
    {
        'key': 'estrella',
        'emoji': '🌟',
        'name': 'Estrella de las Fiestas',
        'label': ['20%', 'OFF'],
        'weight': 5,
        'big': '20%',
        'sub': 'OFF en toda tu compra',
        'extras': [],
        'cond': 'Cupos limitados',
    },
]

PRIZES_BY_KEY = {p['key']: p for p in PRIZES}
SEGMENT_DEG = 360 / len(PRIZES)
SEGMENT_COLORS = [('#a6333e', '#fff8ec'), ('#1c4a41', '#fff8ec'), ('#f2d478', '#163a33')]
CODE_ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'


def _point(angle_deg, radius):
    rad = math.radians(angle_deg)
    return round(radius * math.sin(rad), 3), round(-radius * math.cos(rad), 3)


def _wheel_segments():
    """Porciones de la rueda en un viewBox centrado en 0,0 de radio 100. 0° es arriba."""
    segments = []
    for i, prize in enumerate(PRIZES):
        start, end = i * SEGMENT_DEG - SEGMENT_DEG / 2, i * SEGMENT_DEG + SEGMENT_DEG / 2
        x0, y0 = _point(start, 96)
        x1, y1 = _point(end, 96)
        fill, ink = SEGMENT_COLORS[i % len(SEGMENT_COLORS)]
        segments.append({
            'path': f'M0 0L{x0} {y0}A96 96 0 0 1 {x1} {y1}Z',
            'fill': fill,
            'ink': ink,
            # Como texto: en es-AR la plantilla escribiría los decimales con coma y rompería el SVG.
            'rotate': f'{i * SEGMENT_DEG:g}',
            # Palito en el borde izquierdo de cada porción: queda uno entre cada par de premios.
            'peg_rotate': f'{i * SEGMENT_DEG - SEGMENT_DEG / 2:g}',
            'prize': prize,
        })
    return segments


WHEEL_SEGMENTS = _wheel_segments()


def _read_result(request):
    try:
        raw = request.get_signed_cookie(COOKIE_NAME, salt=COOKIE_SALT, max_age=COOKIE_MAX_AGE)
        data = json.loads(raw)
        prize = PRIZES_BY_KEY[data['p']]
        spun_at = datetime.fromisoformat(data['t'])
        code = str(data['c'])
    except (KeyError, BadSignature, ValueError, TypeError):
        return None
    return {'prize': prize, 'code': code, 'spun_at': spun_at}


def _result_context(result):
    prize = result['prize']
    spun_at = timezone.localtime(result['spun_at'])
    day = spun_at.strftime('%d/%m')
    if spun_at.date() == timezone.localdate():
        deadline = f'hasta hoy ({day})'
    else:
        deadline = f'hasta el {day}'
    message = (
        f'¡Hola! En la ruleta navideña de El Guri Mates me tocó «{prize["name"]}». '
        f'Mi código es {result["code"]}. 🎄'
    )
    return {
        'prize': prize,
        'index': PRIZES.index(prize),
        # Giro que deja la porción del premio bajo la flecha de arriba.
        'rest_angle': f'{(360 - PRIZES.index(prize) * SEGMENT_DEG) % 360:g}',
        'cond': prize['cond'].format(deadline=deadline),
        'big_is_long': len(prize['big']) > 7,
        'code': result['code'],
        'spun_at': spun_at,
        'claim_url': f'https://wa.me/{settings.WHATSAPP_NUMBER}?text={quote(message)}',
    }


@never_cache
def ruleta(request):
    # Para probar desde el celular sin gastar el intento: entrar logueado como staff con ?reiniciar=1.
    if request.GET.get('reiniciar') and request.user.is_staff:
        response = redirect('catalog:ruleta')
        response.delete_cookie(COOKIE_NAME)
        return response

    result = _read_result(request)
    return render(request, 'catalog/ruleta.html', {
        'segments': WHEEL_SEGMENTS,
        'segment_deg_js': f'{SEGMENT_DEG:g}',
        'result': _result_context(result) if result else None,
    })


@never_cache
@require_POST
def ruleta_girar(request):
    result = _read_result(request)
    if result is None:
        prize = random.SystemRandom().choices(PRIZES, weights=[p['weight'] for p in PRIZES])[0]
        code = 'NAV-' + ''.join(secrets.choice(CODE_ALPHABET) for _ in range(4))
        result = {'prize': prize, 'code': code, 'spun_at': timezone.now()}

    context = _result_context(result)
    if request.headers.get('Accept') == 'application/json':
        response = JsonResponse({
            'index': context['index'],
            'html': render_to_string('catalog/_ruleta_result.html', {'result': context}, request),
        })
    else:
        response = redirect('catalog:ruleta')

    response.set_signed_cookie(
        COOKIE_NAME,
        json.dumps({'p': result['prize']['key'], 'c': result['code'], 't': result['spun_at'].isoformat()}),
        salt=COOKIE_SALT,
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        samesite='Lax',
        secure=request.is_secure(),
    )
    return response
