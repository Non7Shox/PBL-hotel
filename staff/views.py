from datetime import date, timedelta

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from bookings import notify
from bookings.models import Booking
from rooms.models import Floor, Room

from .decorators import is_hotel_admin, role_required, staff_required
from .forms import DeskBookingForm
from .models import StaffProfile
from .reports import analytics, occupancy_grid

STATUS_COLUMNS = [
    (Booking.STATUS_PENDING, "Новые заявки"),
    (Booking.STATUS_CONFIRMED, "Подтверждённые"),
    (Booking.STATUS_CHECKED_IN, "В отеле"),
]

ACTION_LABELS = {
    Booking.STATUS_CONFIRMED: "Подтвердить",
    Booking.STATUS_CHECKED_IN: "Заселить",
    Booking.STATUS_CHECKED_OUT: "Выселить",
    Booking.STATUS_CANCELLED: "Отменить",
    Booking.STATUS_NO_SHOW: "Не приехал",
}

STATUS_CSS = {
    Booking.STATUS_PENDING: 'status-pending',
    Booking.STATUS_CONFIRMED: 'status-confirmed',
    Booking.STATUS_CHECKED_IN: 'status-in',
    Booking.STATUS_CHECKED_OUT: 'status-out',
    Booking.STATUS_CANCELLED: 'status-cancelled',
    Booking.STATUS_NO_SHOW: 'status-noshow',
}


def _panel_nav(request, section):
    """Боковое меню админ-панели: видно только тем, кому доступна админ-панель."""
    return {'section': section, 'hide_side': not is_hotel_admin(request.user)}


@staff_required
def dashboard(request):
    """Пульт ресепшена: загрузка, заезды, выезды, требующие внимания заявки."""
    today = timezone.localdate()
    tomorrow = today + timedelta(days=1)
    bookings = Booking.objects.select_related('room', 'room__floor')

    arrivals = bookings.filter(check_in=today, status__in=(Booking.STATUS_PENDING, Booking.STATUS_CONFIRMED))
    departures = bookings.filter(check_out=today, status=Booking.STATUS_CHECKED_IN)
    in_house = bookings.filter(status=Booking.STATUS_CHECKED_IN)

    context = {
        'today': today,
        'arrivals': arrivals,
        'departures': departures,
        'in_house': in_house,
        'pending': bookings.filter(status=Booking.STATUS_PENDING).order_by('check_in')[:10],
        'upcoming': bookings.filter(
            check_in__gt=today, status__in=(Booking.STATUS_PENDING, Booking.STATUS_CONFIRMED)
        ).order_by('check_in')[:10],
        'columns': [
            (label, bookings.filter(status=status).order_by('check_in')[:12])
            for status, label in STATUS_COLUMNS
        ],
        'kpi': {
            'arrivals': arrivals.count(),
            'departures': departures.count(),
            'in_house': in_house.count(),
            'pending': bookings.filter(status=Booking.STATUS_PENDING).count(),
            'free_tonight': Room.objects.filter(is_active=True)
            .exclude(pk__in=bookings.filter(
                status__in=Booking.ACTIVE_STATUSES, check_in__lt=tomorrow, check_out__gt=today,
            ).values('room_id'))
            .count(),
        },
        'occupancy': _occupancy(bookings, today, tomorrow),
        'revenue_month': bookings.filter(
            status=Booking.STATUS_CHECKED_OUT, check_out__year=today.year, check_out__month=today.month
        ).aggregate(total=Sum('total_price'))['total'] or 0,
        'action_labels': ACTION_LABELS,
        'status_css': STATUS_CSS,
    }
    context.update(_panel_nav(request, 'desk'))
    return render(request, 'staff/dashboard.html', context)


def _occupancy(bookings, day, next_day):
    total = Room.objects.filter(is_active=True).count()
    if not total:
        return 0
    busy = bookings.filter(
        status__in=Booking.ACTIVE_STATUSES, check_in__lt=next_day, check_out__gt=day
    ).values('room_id').distinct().count()
    return round(busy * 100 / total)


@staff_required
def rooms_board(request):
    """Список номеров: статус уборки, кто живёт сейчас, ближайший заезд."""
    today = timezone.localdate()
    rooms = (
        Room.objects.select_related('floor')
        .annotate(
            active_bookings=Count('bookings', filter=Q(bookings__status__in=Booking.ACTIVE_STATUSES)),
        )
        .order_by('floor__number', 'room_number')
    )
    context = {
        'floors': Floor.objects.all().order_by('number'),
        'rooms': rooms,
        'occupied_ids': set(
            Booking.objects.filter(
                status=Booking.STATUS_CHECKED_IN, check_in__lte=today, check_out__gt=today
            ).values_list('room_id', flat=True)
        ),
        'today': today,
    }
    context.update(_panel_nav(request, 'desk'))
    return render(request, 'staff/rooms_board.html', context)


@staff_required
def desk_booking(request):
    """Ручное бронирование на стойке — для звонков и гостей без интернета."""
    form = DeskBookingForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        booking = form.save()
        notify.booking_created(booking)
        messages.success(request, f"Бронь {booking.code} создана на стойке.")
        return redirect('bookings:booking_detail', code=booking.code)

    context = {
        'form': form,
        'recent': Booking.objects.select_related('room').order_by('-created_at')[:8],
    }
    context.update(_panel_nav(request, 'desk'))
    return render(request, 'staff/desk_booking.html', context)


@staff_required
@require_POST
def booking_action(request, pk, action):
    """Смена статуса брони сотрудником: подтвердить, заселить, выселить, отменить."""
    booking = get_object_or_404(Booking.objects.select_related('room'), pk=pk)
    try:
        booking.set_status(action)
    except ValidationError as error:
        messages.error(request, error.messages[0])
    else:
        notify.status_changed(booking, actor=request.user.get_full_name() or request.user.username)
        messages.success(request, f"{booking.code}: {booking.get_status_display()}")

    next_url = request.POST.get('next') or request.META.get('HTTP_REFERER')
    return redirect(next_url or 'staff:dashboard')


@staff_required
@require_POST
def housekeeping_action(request, pk):
    """Служба уборки / менеджер меняет статус готовности номера."""
    room = get_object_or_404(Room, pk=pk)
    new_status = request.POST.get('housekeeping')
    valid = {value for value, _label in Room.HOUSEKEEPING_CHOICES}
    if new_status not in valid:
        messages.error(request, "Неизвестный статус уборки.")
    else:
        room.housekeeping = new_status
        room.save(update_fields=['housekeeping'])
        messages.success(request, f"Номер {room.display_number}: {room.get_housekeeping_display()}")
    return redirect('staff:rooms_board')



@staff_required
@require_POST
def booking_bulk_pending(request, action):
    """Массовое действие над новыми заявками (pending): confirmed или cancelled."""
    if action not in (Booking.STATUS_CONFIRMED, Booking.STATUS_CANCELLED):
        messages.error(request, "Недопустимое массовое действие.")
        return redirect('staff:dashboard')

    qs = Booking.objects.select_related('room').filter(status=Booking.STATUS_PENDING)
    updated = 0
    actor = request.user.get_full_name() or request.user.username
    for booking in qs:
        try:
            booking.set_status(action)
        except ValidationError:
            continue
        notify.status_changed(booking, actor=actor)
        updated += 1

    verb = "Подтверждено" if action == Booking.STATUS_CONFIRMED else "Отменено"
    messages.success(request, f"{verb} заявок: {updated}.")
    return redirect('staff:dashboard')

@staff_required
def grid(request):
    """???????? ????????? ??????? ?? ????."""
    today = timezone.localdate()
    start_raw = request.GET.get('start')
    start = today
    if start_raw:
        try:
            start = date.fromisoformat(start_raw)
        except ValueError:
            start = today

    try:
        days_count = max(1, min(60, int(request.GET.get('days', 14))))
    except (TypeError, ValueError):
        days_count = 14

    rows = occupancy_grid(start, days_count)
    days_list = [start + timedelta(days=i) for i in range(days_count)]
    context = {
        'today': today,
        'start': start,
        'prev_start': (start - timedelta(days=7)).isoformat(),
        'next_start': (start + timedelta(days=7)).isoformat(),
        'days': days_list,
        'days_list': days_list,
        'days_count': days_count,
        'rows': rows,
    }
    context.update(_panel_nav(request, 'grid'))
    return render(request, 'staff/grid.html', context)
@staff_required
def analytics_view(request):
    """Аналитика загрузки и выручки за период."""
    today = timezone.localdate()
    try:
        days = max(1, min(90, int(request.GET.get('days', 30))))
    except (TypeError, ValueError):
        days = 30

    data = analytics(today, days)
    context = {
        'today': today,
        'start': today,
        'days': days,
        'analytics': data,
    }
    if isinstance(data, dict):
        context.update(data)
    context.update(_panel_nav(request, 'analytics'))
    return render(request, 'staff/analytics.html', context)
