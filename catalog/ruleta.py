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
PRIZES = [
    {
        'key': 'arbolito',
        'emoji': '🧉',
        'name': 'Regalo listo para el arbolito',
        'label': ['2x1 en', 'bombillas'],
        'weight': 19,
        'headline': '¡Te tocó el regalo listo para el arbolito! 🎄',
        'body': [
            'Llevando cualquier mate de El Guri Mates, te llevás un 2x1 en bombillas + una tarjeta '
            'dedicatoria navideña lista para firmar.',
            '¡Un regalo completo y una bombilla de repuesto para vos! 🧉',
        ],
    },
    {
        'key': 'papa-noel',
        'emoji': '🎅',
        'name': 'La Bolsa de Papá Noel',
        'label': ['$5.000', 'OFF'],
        'weight': 19,
        'headline': '¡Papá Noel pasó por El Guri Mates y te dejó un regalo! 🎅',
        'body': [
            'Tenés $5.000 de descuento para llevarte tu mate y armar el regalo perfecto o sumar esos '
            'accesorios que te faltan.',
            '¡Aprovechá tu beneficio!',
        ],
    },
    {
        'key': 'mate-fiestas',
        'emoji': '✨',
        'name': 'El Mate de las Fiestas',
        'label': ['Grabado', 'gratis'],
        'weight': 19,
        'headline': '¡Te tocó un regalo muy especial! ✨',
        'body': [
            'Te regalamos el grabado personalizado en tu mate. Podés elegir un nombre, una fecha o una '
            'frase corta para hacerlo único.',
            '¡Un detalle que convierte tu mate en un regalo especial!',
        ],
    },
    {
        'key': 'sorpresa',
        'emoji': '🎁',
        'name': 'Sorpresa bajo el árbol',
        'label': ['Bombilla', 'o tapa'],
        'weight': 19,
        'headline': '¡Hay una sorpresa esperándote bajo el árbol! 🎁',
        'body': [
            'Llevando cualquier mate, te regalamos una bombilla o una tapa (¡vos elegís!), además de '
            'una bolsa y un moño navideño para que tu regalo esté listo para entregar.',
            '¡Nosotros nos encargamos de la presentación!',
        ],
    },
    {
        'key': 'campana',
        'emoji': '🔔',
        'name': 'Campana de Descuento',
        'label': ['$4.000 OFF', 'en combo'],
        'weight': 19,
        'headline': '¡Ding, dong! 🔔 ¡Sonó la campana de los descuentos!',
        'body': [
            'Tenés $4.000 OFF en combos de mate + bombilla.',
            '¡Ojo! Este beneficio es válido únicamente {deadline} a las 23 hs.',
            '¡No dejes pasar la oportunidad!',
        ],
    },
    {
        'key': 'estrella',
        'emoji': '🌟',
        'name': 'Estrella de las Fiestas',
        'label': ['20%', 'OFF'],
        'weight': 5,
        'headline': '¡Te llevaste uno de nuestros premios especiales! 🌟',
        'body': [
            '¡Tenés un 20% OFF en tu compra total en El Guri Mates!',
            'Es una oportunidad ideal para elegir ese mate que tanto querías o preparar un regalo '
            'especial para Navidad.',
            '¡Aprovechá tu premio, los cupos son limitados!',
        ],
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
    body = [paragraph.format(deadline=deadline) for paragraph in prize['body']]
    message = (
        f'¡Hola! En la ruleta navideña de El Guri Mates me tocó «{prize["name"]}». '
        f'Mi código es {result["code"]}. 🎄'
    )
    return {
        'prize': prize,
        'index': PRIZES.index(prize),
        # Giro que deja la porción del premio bajo la flecha de arriba.
        'rest_angle': f'{(360 - PRIZES.index(prize) * SEGMENT_DEG) % 360:g}',
        'body': body,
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
