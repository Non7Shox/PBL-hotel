import json, os, random, re, time, urllib.error, urllib.request
import os
import random
from django.http import JsonResponse
from rooms.models import Review
from datetime import timedelta
from datetime import date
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
from django.http import Http404, HttpResponse, JsonResponse, JsonResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from rooms.models import Room
from staff.decorators import is_staff_member, role_required

from telegram_bot.guest import telegram_link
from telegram_bot import conf as tg_conf

from . import notify
from .forms import BookingForm, BookingLookupForm
from .models import Booking

CURRENCY = getattr(settings, 'HOTEL_CURRENCY', '$')
PAYMENT_QR_TOKEN_MAX_AGE = 10 * 60


import json as _json
import urllib.request as _urllib_request
import urllib.error as _urllib_error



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

    if not room.is_bookable:
        messages.error(request, "Этот номер временно недоступен для бронирования.")
        return redirect('rooms:room_detail', pk=room.pk)

    initial = {'guests': 2 if room.capacity >= 2 else 1}
    raw_in = (request.GET.get('check_in') or '').strip()
    raw_out = (request.GET.get('check_out') or '').strip()
    raw_guests = (request.GET.get('guests') or '').strip()
    try:
        if raw_in:
            initial['check_in'] = date.fromisoformat(raw_in)
        if raw_out:
            initial['check_out'] = date.fromisoformat(raw_out)
    except ValueError:
        pass
    if raw_guests.isdigit():
        g_val = int(raw_guests)
        if 1 <= g_val <= room.capacity:
            initial['guests'] = g_val
    form = BookingForm(request.POST or None, room=room, user=request.user, initial=initial)

    if request.method == 'POST' and form.is_valid():
        booking = form.save()
        _remember_booking(request, booking)
        notify.booking_created(booking)
        if booking.status == Booking.STATUS_CONFIRMED:
            messages.success(request, f"Бронь подтверждена. Код брони: {booking.code}.")
            return redirect('bookings:booking_success', code=booking.code)
        messages.success(request, f"Завершите оплату, чтобы подтвердить бронь {booking.code}.")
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
    if request.GET.get('status') == '1':
        return JsonResponse({'is_paid': bool(booking.is_paid)})
    return render(request, 'bookings/booking_success.html', {
        'booking': booking,
        'currency': CURRENCY,
        'telegram_link': telegram_link(booking),
    })


def booking_payment(request, code):
    if request.GET.get('status') == '1':
        b_check = Booking.objects.filter(code=(code or '').strip().upper()).first()
        if b_check is None:
            raise Http404
        return JsonResponse({'is_paid': bool(b_check.is_paid)})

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
        'local_payment_demo_enabled': (
            settings.DEBUG
            and settings.PAYMENT_GATEWAY == 'simulation'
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


def booking_pass_qr(request, code):
    """QR-пропуск гостя: ведёт на страницу заселения, доступную только персоналу."""
    booking = _get_booking_or_none(request, code)
    if booking is None or not booking.is_active:
        raise Http404

    pass_path = reverse('staff:guest_pass', kwargs={'code': booking.code})
    image = qrcode.make(
        f'{settings.SITE_URL.rstrip("/")}{pass_path}',
        image_factory=SvgPathImage, box_size=8, border=4,
    )
    output = BytesIO()
    image.save(output)
    return HttpResponse(output.getvalue(), content_type='image/svg+xml')


@require_POST
def payment_process(request, code):
    with transaction.atomic():
        booking_confirmed = False
        booking = (
            Booking.objects.select_for_update()
            .select_related('room', 'room__floor', 'user')
            .filter(code=(code or '').strip().upper())
            .first()
        )
        if booking is None or not _can_view(request, booking):
            messages.warning(request, "Бронь не найдена.")
            return redirect('bookings:booking_lookup')
        local_demo_submission = (
            settings.DEBUG
            and settings.PAYMENT_GATEWAY == 'simulation'
            and settings.PAYMENT_SIMULATION_ENABLED
            and request.POST.get('payment_method') == Booking.PAYMENT_METHOD_TEST_GATEWAY
            and request.POST.get('action') in ('success', 'fail', 'cancel')
        )
        if (
            not _is_mobile_request(request)
            and booking.code not in request.session.get('qr_payment_codes', [])
            and not local_demo_submission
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
        booking.payment_amount = booking.grand_total
        if action in ('success', 'fail'):
            method_code = {
            Booking.PAYMENT_METHOD_CLICK: 'CLICK',
            Booking.PAYMENT_METHOD_PAYME: 'PAYME',
            Booking.PAYMENT_METHOD_UZUM: 'UZUM',
            Booking.PAYMENT_METHOD_CARD: 'CARD',
            Booking.PAYMENT_METHOD_APPLE_PAY: 'APPLE',
            Booking.PAYMENT_METHOD_TEST_GATEWAY: 'GATEWAY',
        }.get(payment_method, 'GATEWAY')
            booking.payment_id = f'SANDBOX-{method_code}-{secrets.token_urlsafe(8)}'
        else:
            booking.payment_id = None
        booking.is_paid = False
        if action == 'success':
            if payment_method in (
                Booking.PAYMENT_METHOD_CLICK,
                Booking.PAYMENT_METHOD_PAYME,
                Booking.PAYMENT_METHOD_UZUM,
            ) and os.getenv('DEVSMS_TOKEN', '').strip():
                sms_phone = (request.POST.get('sms_phone') or '').strip()
                sms_code = (request.POST.get('sms_code') or '').strip()
                otp_ok, otp_err = verify_devsms_otp(request, sms_phone, sms_code)
                if not otp_ok:
                    messages.error(request, otp_err)
                    return redirect('bookings:booking_payment', code=booking.code)
            booking.payment_status = Booking.PAYMENT_PAID
            booking.is_paid = True
            if booking.status == Booking.STATUS_PENDING:
                booking.status = Booking.STATUS_CONFIRMED
                booking_confirmed = True
            messages.success(request, "Оплата прошла успешно.")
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
            'is_paid', 'payment_id', 'status', 'status_changed_at', 'updated_at',
        ))
        if booking_confirmed:
            transaction.on_commit(lambda: notify.status_changed(booking))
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

    review_user = booking.user or (request.user if request.user.is_authenticated else None)
    existing_review = None
    if review_user is not None:
        existing_review = Review.objects.filter(room=booking.room, user=review_user).first()
    can_review = (booking.status == Booking.STATUS_CHECKED_OUT and review_user is not None)

    context = {
        'booking': booking,
        'history': history,
        'addon_choices': [(k, v[0], v[1], k in (booking.addons or [])) for k, v in Booking.ADDON_CATALOG.items()],
        'can_pay_desk': (booking.status == Booking.STATUS_CHECKED_IN and not booking.is_paid),
        'can_extend_night': booking.status in (Booking.STATUS_PENDING, Booking.STATUS_CONFIRMED, Booking.STATUS_CHECKED_IN),
        'can_cancel': booking.is_cancellable,
        'can_review': can_review,
        'existing_review': existing_review,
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
    payload['available'] = room.is_bookable and Booking.is_room_free(room, check_in, check_out)
    payload['message'] = (
        "Номер свободен на выбранные даты."
        if payload['available']
        else "На эти даты номер уже забронирован — выберите другой период."
    )
    return JsonResponse(payload)


@require_POST
def booking_checkin(request, code):
    """Онлайн-чек-ин гостя и выдача цифрового ключа доступа."""
    booking = _get_booking_or_none(request, code)
    if not booking:
        raise Http404("Бронирование не найдено.")

    if booking.status in (Booking.STATUS_CANCELLED, Booking.STATUS_CHECKED_OUT, Booking.STATUS_NO_SHOW):
        messages.error(request, "Онлайн-чек-ин недоступен для этой брони.")
        return redirect('bookings:booking_detail', code=booking.code)

    arrival_time = (request.POST.get('arrival_time') or '').strip()[:20]
    notes = (request.POST.get('special_requests') or '').strip()
    if arrival_time:
        booking.arrival_time = arrival_time
    if notes:
        booking.special_requests = notes
    if not booking.digital_key:
        from .models import generate_digital_key
        booking.digital_key = generate_digital_key()
    booking.checked_in_online_at = timezone.now()
    booking.save(update_fields=['arrival_time', 'special_requests', 'digital_key', 'checked_in_online_at', 'updated_at'])

    if booking.telegram_chat_id:
        tg_conf.send_later(
            booking.telegram_chat_id,
            f"Онлайн-чек-ин оформлен по брони <b>{booking.code}</b> ({booking.room.title}).\n"
            f"Ваш цифровой ключ: <code>{booking.digital_key}</code>"
            + (f"\nВремя прибытия: {booking.arrival_time}" if booking.arrival_time else ""),
        )

    messages.success(request, f"Онлайн-чек-ин выполнен. Ваш цифровой ключ: {booking.digital_key}")
    return redirect('bookings:booking_detail', code=booking.code)


@require_POST
def booking_addons(request, code):
    """Обновление списка дополнительных услуг брони и пересчёт итога."""
    booking = _get_booking_or_none(request, code)
    if not booking:
        raise Http404("Бронирование не найдено.")

    if booking.status in (Booking.STATUS_CANCELLED, Booking.STATUS_CHECKED_OUT, Booking.STATUS_NO_SHOW):
        messages.error(request, "Изменение услуг недоступно для завершённой или отменённой брони.")
        return redirect('bookings:booking_detail', code=booking.code)

    selected = [k for k in request.POST.getlist('addons') if k in Booking.ADDON_CATALOG]
    booking.addons = selected
    booking.addons_total = booking.calculate_addons_total(selected)
    paid_so_far = booking.payment_amount or 0
    if booking.is_paid and booking.grand_total > paid_so_far:
        booking.is_paid = False
        booking.payment_status = Booking.PAYMENT_UNPAID
    booking.save(update_fields=['addons', 'addons_total', 'is_paid', 'payment_status', 'updated_at'])

    messages.success(request, f"Дополнительные услуги обновлены (сумма доп. услуг: {CURRENCY}{booking.addons_total}).")
    return redirect('bookings:booking_detail', code=booking.code)


@require_POST
def booking_extend(request, code):
    """Продление проживания на +1 ночь, если номер свободен."""
    booking = _get_booking_or_none(request, code)
    if not booking:
        raise Http404("Бронирование не найдено.")

    if booking.status not in (Booking.STATUS_PENDING, Booking.STATUS_CONFIRMED, Booking.STATUS_CHECKED_IN):
        messages.error(request, "Продлить можно только активное бронирование.")
        return redirect('bookings:booking_detail', code=booking.code)

    new_check_out = booking.check_out + timedelta(days=1)
    if not Booking.is_room_free(booking.room, booking.check_out, new_check_out, exclude_pk=booking.pk):
        messages.warning(request, f"На ночь с {booking.check_out:%d.%m.%Y} по {new_check_out:%d.%m.%Y} номер уже занят.")
        return redirect('bookings:booking_detail', code=booking.code)

    booking.check_out = new_check_out
    booking.total_price = booking.recalculate_total()
    paid_so_far = booking.payment_amount or 0
    if booking.is_paid and booking.grand_total > paid_so_far:
        booking.is_paid = False
        booking.payment_status = Booking.PAYMENT_UNPAID
    booking.save(update_fields=['check_out', 'total_price', 'is_paid', 'payment_status', 'updated_at'])

    messages.success(request, f"Проживание продлено до {new_check_out:%d.%m.%Y}. Новый итог: {CURRENCY}{booking.grand_total}.")
    return redirect('bookings:booking_detail', code=booking.code)
@role_required('manager', 'receptionist')
@require_POST
def booking_pay_desk(request, code):
    """Фиксация подтверждённой оплаты на стойке сотрудником ресепшна."""
    with transaction.atomic():
        booking = get_object_or_404(
            Booking.objects.select_for_update().select_related('room'),
            code=(code or '').strip().upper(),
        )
        if booking.status != Booking.STATUS_CHECKED_IN:
            messages.error(request, "Оплату на стойке можно зафиксировать после заселения гостя.")
            return redirect('bookings:booking_detail', code=booking.code)
        if booking.is_paid:
            messages.info(request, "Эта бронь уже отмечена как оплаченная.")
            return redirect('bookings:booking_detail', code=booking.code)

        booking.is_paid = True
        booking.payment_status = Booking.PAYMENT_PAID
        booking.payment_method = Booking.PAYMENT_METHOD_DESK
        booking.payment_amount = booking.grand_total
        booking.payment_id = f"DESK-{booking.code}"
        booking.save(update_fields=(
            'is_paid', 'payment_status', 'payment_method',
            'payment_amount', 'payment_id', 'updated_at',
        ))

    messages.success(request, f"Оплата через стойку ресепшн проведена ({CURRENCY}{booking.grand_total}).")
    return redirect('bookings:booking_detail', code=booking.code)


@require_POST
def booking_review(request, code):
    """Публикация или обновление отзыва гостем после выселения (STATUS_CHECKED_OUT)."""
    booking = _get_booking_or_none(request, code)
    if booking is None:
        messages.warning(request, "Бронь не найдена. Проверьте код брони и e-mail.")
        return redirect('bookings:booking_lookup')

    if booking.status != Booking.STATUS_CHECKED_OUT:
        messages.error(request, "Оставить отзыв можно только после завершения проживания (выезда).")
        return redirect('bookings:booking_detail', code=booking.code)

    review_user = booking.user or (request.user if request.user.is_authenticated else None)
    if review_user is None:
        messages.info(request, "Войдите в аккаунт, чтобы опубликовать отзыв от вашего имени.")
        return redirect('accounts:login')

    try:
        rating = int(request.POST.get('rating', 5))
    except (TypeError, ValueError):
        rating = 5
    rating = max(1, min(5, rating))
    comment = (request.POST.get('comment') or '').strip()

    if not comment:
        messages.error(request, "Напишите пару слов о вашем проживании.")
        return redirect('bookings:booking_detail', code=booking.code)

    Review.objects.update_or_create(
        room=booking.room,
        user=review_user,
        defaults={
            'rating': rating,
            'comment': comment,
            'is_published': True,
        },
    )
    messages.success(request, "Спасибо! Ваш отзыв после выселения опубликован.")
    return redirect('bookings:booking_detail', code=booking.code)


def _normalize_uz_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 9:
        return f"998{digits}"
    if digits.startswith("998") and len(digits) == 12:
        return digits
    return digits


def send_devsms_otp(request, phone: str) -> tuple[bool, str]:
    token = os.getenv("DEVSMS_TOKEN", "").strip()
    service_name = os.getenv("DEVSMS_SERVICE_NAME", "PBL-hotel").strip()
    template_type = int(os.getenv("DEVSMS_TEMPLATE_TYPE", "1"))

    if not token:
        return False, "Не настроен DEVSMS_TOKEN на сервере."

    normalized_phone = _normalize_uz_phone(phone)
    if not re.fullmatch(r"998\d{9}", normalized_phone):
        return False, "Введите корректный номер в формате +998XXXXXXXXX."

    otp_code = f"{random.randint(100000, 999999)}"
    payload = {
        "phone": normalized_phone,
        "type": "universal_otp",
        "template_type": template_type,
        "service_name": service_name,
        "otp_code": otp_code,
    }

    req = urllib.request.Request(
        "https://devsms.uz/api/sms/send",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_raw = e.read().decode("utf-8", errors="ignore")
        try:
            err_json = json.loads(err_raw)
            return False, err_json.get("error") or f"Ошибка DevSMS ({e.code})"
        except Exception:
            return False, f"Ошибка DevSMS ({e.code}): {err_raw}"
    except Exception as e:
        return False, f"Ошибка соединения с DevSMS: {e}"

    if not body.get("success"):
        return False, body.get("error") or "Не удалось отправить SMS-код."

    request.session["payment_otp"] = {
        "phone": normalized_phone,
        "code": otp_code,
        "expires_at": time.time() + 180,
        "attempts": 0,
    }
    request.session.modified = True
    return True, "SMS-код отправлен."


def verify_devsms_otp(request, phone: str, code: str) -> tuple[bool, str]:
    otp_data = request.session.get("payment_otp")
    if not otp_data:
        return False, "Сначала запросите SMS-код."

    if time.time() > otp_data.get("expires_at", 0):
        request.session.pop("payment_otp", None)
        return False, "Срок действия кода истёк. Запросите новый код."

    if otp_data.get("attempts", 0) >= 5:
        request.session.pop("payment_otp", None)
        return False, "Превышено число попыток. Запросите новый код."

    if _normalize_uz_phone(phone) != otp_data.get("phone"):
        return False, "Номер телефона не совпадает с номером для SMS."

    otp_data["attempts"] = otp_data.get("attempts", 0) + 1
    request.session["payment_otp"] = otp_data
    request.session.modified = True

    if (code or "").strip() != otp_data.get("code"):
        return False, "Неверный код подтверждения."

    request.session.pop("payment_otp", None)
    return True, "Код подтверждён."


@require_POST
def send_payment_otp_view(request):
    try:
        data = json.loads(request.body.decode("utf-8") or "{}")
    except Exception:
        data = request.POST

    phone = (data.get("phone") or "").strip()
    ok, message = send_devsms_otp(request, phone)
    return JsonResponse({"ok": ok, "message": message}, status=200 if ok else 400)
