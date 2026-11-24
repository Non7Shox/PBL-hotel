from django.http import JsonResponse
from datetime import datetime
from io import BytesIO
import secrets

import qrcode
from qrcode.image.svg import SvgPathImage
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.db import transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from rooms.models import Room
from staff.decorators import is_staff_member

from telegram_bot.guest import telegram_link

from . import notify
from .forms import BookingForm, BookingLookupForm
from .models import Booking

CURRENCY = getattr(settings, 'HOTEL_CURRENCY', '$')
PAYMENT_QR_TOKEN_MAX_AGE = 10 * 60


def _is_mobile_request(request):
    user_agent = request.META.get('HTTP_USER_AGENT', '').lower()
    return any(device in user_agent for device in ('iphone', 'ipod', 'android', 'mobile'))


def _booking_from_qr(request, code):
    token = request.GET.get('qr')
    if not token or not _is_mobile_request(request):
        return None
    try:
        token_code = signing.loads(
            token,
            salt='bookings.payment_qr',
            max_age=PAYMENT_QR_TOKEN_MAX_AGE,
        )
    except signing.BadSignature:
        return None
    normalized_code = (code or '').strip().upper()
    if token_code != normalized_code:
        return None
    return (
        Booking.objects.select_related('room', 'room__floor', 'user')
        .filter(code=normalized_code)
        .first()
    )


def _remember_booking(request, booking):
    """Запоминаем код брони в сессии: так гость без аккаунта видит свою бронь."""
    codes = [code for code in request.session.get('booking_codes', []) if code != booking.code]
    codes.append(booking.code)
    request.session['booking_codes'] = codes[-10:]


def _can_view(request, booking):
    if is_staff_member(request.user):
        return True
    if booking.user_id and request.user.is_authenticated and booking.user_id == request.user.id:
        return True
    return booking.code in request.session.get('booking_codes', [])


def _get_booking_or_none(request, code):
    booking = (
        Booking.objects.select_related('room', 'room__floor', 'user')
        .filter(code=(code or '').strip().upper())
        .first()
    )
    if booking and _can_view(request, booking):
        return booking
    return None


def _upcoming_bookings(room):
    return Booking.objects.filter(
        room=room,
        status__in=Booking.ACTIVE_STATUSES,
        check_out__gte=timezone.localdate(),
    ).order_by('check_in')


def booking_create(request, pk):
    """Онлайн-бронирование выбранного номера."""
    room = get_object_or_404(Room.objects.select_related('floor'), pk=pk)

    if not room.is_active:
        messages.error(request, "Этот номер временно снят с продажи.")
        return redirect('rooms:room_detail', pk=room.pk)

    initial = {'guests': 2 if room.capacity >= 2 else 1}
    form = BookingForm(request.POST or None, room=room, user=request.user, initial=initial)

    if request.method == 'POST' and form.is_valid():
        booking = form.save()
        _remember_booking(request, booking)
        notify.booking_created(booking)
        messages.success(request, f"Заявка принята. Код брони: {booking.code}.")
        return redirect('bookings:booking_payment', code=booking.code)

    context = {
        'room': room,
        'form': form,
        'upcoming': _upcoming_bookings(room),
        'currency': CURRENCY,
    }
    return render(request, 'bookings/booking_form.html', context)


def booking_success(request, code):
    """Страница подтверждения: код брони, детали, следующие шаги."""
    booking = _get_booking_or_none(request, code)
    if booking is None:
        raise Http404
    return render(request, 'bookings/booking_success.html', {
        'booking': booking,
        'currency': CURRENCY,
        'telegram_link': telegram_link(booking),
    })


def booking_payment(request, code):
    booking = _get_booking_or_none(request, code)
    if booking is None:
        booking = _booking_from_qr(request, code)
        if booking:
            _remember_booking(request, booking)
            request.session.setdefault('qr_payment_codes', [])
            if booking.code not in request.session['qr_payment_codes']:
                request.session['qr_payment_codes'].append(booking.code)
                request.session['qr_payment_codes'] = request.session['qr_payment_codes'][-10:]
            return redirect('bookings:booking_payment', code=booking.code)
    if booking is None:
        raise Http404
    return render(request, 'bookings/payment.html', {
        'booking': booking,
        'currency': CURRENCY,
        'payment_simulation_enabled': (
            settings.PAYMENT_GATEWAY == 'simulation'
            and settings.PAYMENT_SIMULATION_ENABLED
        ),
        'selected_payment_method': (
            booking.payment_method or Booking.PAYMENT_METHOD_CARD
        ),
        'payment_qr_url': reverse(
            'bookings:booking_payment_qr',
            kwargs={'code': booking.code},
        ),
    })


def booking_payment_qr(request, code):
    booking = _get_booking_or_none(request, code)
    if (
        booking is None
        or booking.is_paid
        or booking.status == Booking.STATUS_CANCELLED
        or _is_mobile_request(request)
        or settings.PAYMENT_GATEWAY != 'simulation'
        or not settings.PAYMENT_SIMULATION_ENABLED
    ):
        raise Http404

    token = signing.dumps(
        booking.code,
        salt='bookings.payment_qr',
        compress=True,
    )
    payment_path = reverse('bookings:booking_payment', kwargs={'code': booking.code})
    payment_url = f'{settings.SITE_URL.rstrip("/")}{payment_path}?qr={token}'
    image = qrcode.make(payment_url, image_factory=SvgPathImage, box_size=8, border=4)
    output = BytesIO()
    image.save(output)
    return HttpResponse(output.getvalue(), content_type='image/svg+xml')


@require_POST
def payment_process(request, code):
    with transaction.atomic():
        booking = (
            Booking.objects.select_for_update()
            .select_related('room', 'room__floor', 'user')
            .filter(code=(code or '').strip().upper())
            .first()
        )
        if booking is None or not _can_view(request, booking):
            messages.warning(request, "Бронь не найдена.")
            return redirect('bookings:booking_lookup')
        if (
            not _is_mobile_request(request)
            and booking.code not in request.session.get('qr_payment_codes', [])
        ):
            messages.error(request, "Откройте QR-код на телефоне, чтобы продолжить оплату.")
            return redirect('bookings:booking_payment', code=booking.code)
        if booking.is_paid:
            return redirect('bookings:booking_success', code=booking.code)
        if booking.status == Booking.STATUS_CANCELLED:
            messages.error(request, "Нельзя оплатить отменённую бронь.")
            return redirect('bookings:booking_detail', code=booking.code)
        if (
            settings.PAYMENT_GATEWAY != 'simulation'
            or not settings.PAYMENT_SIMULATION_ENABLED
        ):
            messages.error(request, "Тестовая оплата отключена. Выберите другой способ оплаты.")
            return redirect('bookings:booking_payment', code=booking.code)

        action = request.POST.get('action')
        payment_method = request.POST.get(
            'payment_method',
            Booking.PAYMENT_METHOD_TEST_GATEWAY,
        )
        if payment_method not in (
            Booking.PAYMENT_METHOD_CLICK,
        Booking.PAYMENT_METHOD_PAYME,
        Booking.PAYMENT_METHOD_UZUM,
        Booking.PAYMENT_METHOD_CARD,
            Booking.PAYMENT_METHOD_APPLE_PAY,
            Booking.PAYMENT_METHOD_TEST_GATEWAY,
        ):
            messages.error(
                request,
                "Выберите один из доступных способов тестовой оплаты.",
            )
            return redirect('bookings:booking_payment', code=booking.code)

        booking.payment_method = payment_method
        booking.payment_amount = booking.total_price
        if action in ('success', 'fail'):
            method_code = {
                Booking.PAYMENT_METHOD_CLICK: 'CLICK',
            Booking.PAYMENT_METHOD_PAYME: 'PAYME',
            Booking.PAYMENT_METHOD_UZUM: 'UZUM',
            Booking.PAYMENT_METHOD_CARD: 'CARD',
                Booking.PAYMENT_METHOD_APPLE_PAY: 'APPLE',
                Booking.PAYMENT_METHOD_TEST_GATEWAY: 'GATEWAY',
            }[payment_method]
            booking.payment_id = f'SANDBOX-{method_code}-{secrets.token_urlsafe(8)}'
        else:
            booking.payment_id = None
        booking.is_paid = False
        if action == 'success':
            booking.payment_status = Booking.PAYMENT_PAID
            booking.is_paid = True
            messages.success(request, "Тестовая оплата прошла успешно.")
        elif action == 'fail':
            booking.payment_status = Booking.PAYMENT_FAILED
            messages.error(request, "Тестовая оплата не прошла. Попробуйте ещё раз.")
        elif action == 'cancel':
            booking.payment_status = Booking.PAYMENT_CANCELLED
            messages.info(request, "Оплата отменена. Бронь не оплачена.")
        else:
            messages.error(request, "Неизвестный результат оплаты.")
            return redirect('bookings:booking_payment', code=booking.code)
        booking.save(update_fields=(
            'payment_status', 'payment_method', 'payment_amount',
            'is_paid', 'payment_id', 'updated_at',
        ))
        return redirect('bookings:booking_success', code=booking.code)


def apple_pay_domain_association(request):
    association_path = settings.APPLE_PAY_DOMAIN_ASSOCIATION_PATH
    try:
        with open(association_path, 'rb') as association_file:
            contents = association_file.read()
    except OSError as exc:
        raise Http404("Файл подтверждения домена Apple Pay не установлен.") from exc
    response = HttpResponse(contents, content_type='application/octet-stream')
    response['X-Content-Type-Options'] = 'nosniff'
    return response


def booking_detail(request, code):
    """Детали брони с историей статусов и кнопкой отмены."""
    booking = _get_booking_or_none(request, code)
    if booking is None:
        messages.warning(request, "Бронь не найдена. Проверьте код брони и e-mail.")
        return redirect('bookings:booking_lookup')

    history = [(booking.created_at, "Заявка создана")]
    if booking.status != Booking.STATUS_PENDING and booking.status_changed_at:
        history.append((booking.status_changed_at, booking.get_status_display()))

    context = {
        'booking': booking,
        'history': history,
        'can_cancel': booking.is_cancellable,
        'telegram_link': telegram_link(booking),
        'currency': CURRENCY,
    }
    return render(request, 'bookings/booking_detail.html', context)


@require_POST
def booking_cancel(request, code):
    """Отмена брони гостем — не позднее 24 часов до заезда."""
    booking = _get_booking_or_none(request, code)
    if booking is None:
        messages.warning(request, "Бронь не найдена.")
        return redirect('bookings:booking_lookup')

    if not booking.is_cancellable:
        messages.error(request, "Эту бронь нельзя отменить онлайн — позвоните на ресепшн.")
        return redirect('bookings:booking_detail', code=booking.code)

    booking.cancel()
    notify.status_changed(booking, actor="гость на сайте")
    messages.info(request, f"Бронь {booking.code} отменена.")
    return redirect('bookings:booking_detail', code=booking.code)


@login_required
def my_bookings(request):
    """Все брони авторизованного гостя: активные и архив."""
    bookings = list(
        Booking.objects.filter(user=request.user)
        .select_related('room', 'room__floor')
        .order_by('-created_at')
    )
    context = {
        'active_bookings': [b for b in bookings if b.is_active],
        'history_bookings': [b for b in bookings if not b.is_active],
        'total_spent': sum(
            (b.total_price or 0) for b in bookings if b.status == Booking.STATUS_CHECKED_OUT
        ),
        'currency': CURRENCY,
    }
    return render(request, 'bookings/my_bookings.html', context)


def booking_lookup(request):
    """Поиск брони по коду и e-mail — для гостей без аккаунта."""
    form = BookingLookupForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        booking = Booking.objects.filter(
            code=form.cleaned_data['code'],
            guest_email__iexact=form.cleaned_data['email'],
        ).first()
        if booking:
            _remember_booking(request, booking)
            return redirect('bookings:booking_detail', code=booking.code)
        form.add_error(None, "Бронь с таким кодом и e-mail не найдена. Проверьте данные из письма.")

    return render(request, 'bookings/booking_lookup.html', {'form': form})


def availability_api(request):
    """JSON-расчёт стоимости и доступности — используется в JS формы брони."""
    room_id = request.GET.get('room')
    raw_in = request.GET.get('check_in')
    raw_out = request.GET.get('check_out')

    if not (room_id and raw_in and raw_out):
        return JsonResponse({'ok': False, 'error': 'missing_params'}, status=400)

    room = get_object_or_404(Room, pk=room_id)
    try:
        check_in = datetime.strptime(raw_in, '%Y-%m-%d').date()
        check_out = datetime.strptime(raw_out, '%Y-%m-%d').date()
    except ValueError:
        return JsonResponse({'ok': False, 'error': 'bad_date'}, status=400)

    payload = {
        'ok': True,
        'currency': CURRENCY,
        'price_per_night': float(room.price_per_night),
        'nights': 0,
        'total': 0.0,
        'available': False,
        'message': '',
    }

    if check_out <= check_in:
        payload['message'] = "Дата выезда должна быть позже даты заезда."
        return JsonResponse(payload)

    nights = (check_out - check_in).days
    payload['nights'] = nights
    payload['total'] = round(float(room.get_price_for_dates(check_in, check_out)), 2)
    payload['available'] = Booking.is_room_free(room, check_in, check_out)
    payload['message'] = (
        "Номер свободен на выбранные даты."
        if payload['available']
        else "На эти даты номер уже забронирован — выберите другой период."
    )
    return JsonResponse(payload)


def booking_payment_status(request, code):
    booking = _get_booking_or_none(request, code)
    if booking is None:
        return JsonResponse({'is_paid': False, 'status': 'not_found'}, status=404)
    return JsonResponse({
        'is_paid': bool(booking.is_paid),
        'payment_status': booking.payment_status,
        'status': booking.status,
    })
