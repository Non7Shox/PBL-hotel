from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from bookings.models import Booking
from rooms.models import Amenity, Room

from .models import StaffProfile
from .reports import analytics, occupancy_grid


class FeatureTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.wifi = Amenity.objects.create(name='Wi-Fi')
        self.cheap = Room.objects.create(title='A', description='-', price_per_night=50, capacity=2)
        self.fancy = Room.objects.create(title='B', description='-', price_per_night=200, capacity=4)
        self.fancy.amenities.add(self.wifi)
        self.booking = Booking.objects.create(
            room=self.cheap, check_in=self.today, check_out=self.today + timedelta(days=2),
            guest_name='G', guest_email='g@example.com', status=Booking.STATUS_CONFIRMED,
        )

    def login(self, role):
        user = User.objects.create_user(role, password='test-pass-123')
        StaffProfile.objects.create(user=user, role=role)
        self.client.force_login(user)

    def match(self, **extra):
        start = self.today + timedelta(days=10)
        params = {'check_in': start, 'check_out': start + timedelta(days=1),
                  'guests': 2, 'priority': 'comfort', **extra}
        return self.client.get(reverse('rooms:matchmaker'), params).context['matches']

    def test_matchmaker_ranks_by_wishes_and_price(self):
        self.assertEqual(self.match(wishes=[self.wifi.pk])[0], self.fancy)
        self.assertEqual(self.match(priority='price', max_price=60)[0], self.cheap)

    def test_matchmaker_excludes_busy_rooms(self):
        matches = self.match(check_in=self.today, check_out=self.today + timedelta(days=1))
        self.assertEqual(matches, [self.fancy])

    def test_grid_spans_cover_whole_window(self):
        for row in occupancy_grid(self.today - timedelta(days=1), 7):
            self.assertEqual(sum(cell['span'] for cell in row['cells']), 7)

    def test_analytics_numbers(self):
        data = analytics(self.today, 2)
        self.assertEqual((data['revenue'], data['occupancy'], data['adr']), (100, 50, 50))

    def test_analytics_view_shows_30_nights_to_managers(self):
        self.login('manager')
        response = self.client.get(reverse('staff:analytics'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['daily']), 30)
        self.assertEqual(response.context['start'], self.today - timedelta(days=14))
        self.assertEqual(response.context['end'], self.today + timedelta(days=15))

    def test_housekeeping_role_only_sees_and_completes_dirty_rooms(self):
        self.cheap.housekeeping = 'dirty'
        self.cheap.save(update_fields=['housekeeping'])
        self.login('housekeeping')

        self.assertEqual(self.client.get(reverse('staff:dashboard')).url, reverse('staff:rooms_board'))
        response = self.client.get(reverse('staff:rooms_board'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context['rooms']), [self.cheap])

        url = reverse('staff:housekeeping_action', args=[self.cheap.pk])
        self.client.post(url, {'housekeeping': 'inspected'})
        self.cheap.refresh_from_db()
        self.assertEqual(self.cheap.housekeeping, 'dirty')

        self.client.post(url, {'housekeeping': 'clean'})
        self.cheap.refresh_from_db()
        self.assertEqual(self.cheap.housekeeping, 'clean')

    def test_receptionist_cannot_change_housekeeping(self):
        self.login('receptionist')
        response = self.client.post(
            reverse('staff:housekeeping_action', args=[self.cheap.pk]),
            {'housekeeping': 'dirty'},
        )

        self.assertEqual(response.status_code, 302)
        self.cheap.refresh_from_db()
        self.assertEqual(self.cheap.housekeeping, 'clean')

    def test_checkout_marks_room_dirty_and_blocks_checkin(self):
        self.booking.status = Booking.STATUS_CHECKED_IN
        self.booking.save(update_fields=['status'])
        self.login('manager')

        response = self.client.post(
            reverse('staff:booking_action', args=[self.booking.pk, Booking.STATUS_CHECKED_OUT]),
        )
        self.assertEqual(response.status_code, 302)
        self.cheap.refresh_from_db()
        self.assertEqual(self.cheap.housekeeping, 'dirty')

        self.booking.status = Booking.STATUS_CONFIRMED
        self.booking.save(update_fields=['status'])
        response = self.client.post(
            reverse('staff:booking_action', args=[self.booking.pk, Booking.STATUS_CHECKED_IN]),
        )
        self.assertEqual(response.status_code, 302)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, Booking.STATUS_CONFIRMED)

    def test_role_access(self):
        urls = [
            reverse('staff:grid'),
            reverse('staff:guest_pass', args=[self.booking.code]),
            reverse('staff:analytics'),
        ]
        expected = {'manager': [200, 200, 200], 'receptionist': [200, 200, 302], 'housekeeping': [302, 302, 302]}
        for role, codes in expected.items():
            self.login(role)
            self.assertEqual([self.client.get(u).status_code for u in urls], codes, role)

    def test_pass_offers_check_in_today(self):
        self.login('receptionist')
        response = self.client.get(reverse('staff:guest_pass', args=[self.booking.code]))
        self.assertTrue(response.context['can_check_in'])

    def test_qr_hidden_from_strangers(self):
        url = reverse('bookings:booking_pass_qr', args=[self.booking.code])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.login('receptionist')
        self.assertEqual(self.client.get(url)['Content-Type'], 'image/svg+xml')
