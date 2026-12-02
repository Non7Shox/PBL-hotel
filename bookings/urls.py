from django.urls import path

from . import views

app_name = 'bookings'

urlpatterns = [
    path("payment/send-otp/", views.send_payment_otp_view, name="send_payment_otp"),
    path('new/<int:pk>/', views.booking_create, name='booking_create'),
    path('mine/', views.my_bookings, name='my_bookings'),
    path('lookup/', views.booking_lookup, name='booking_lookup'),
    path('api/availability/', views.availability_api, name='availability_api'),
    path('<str:code>/pass.svg', views.booking_pass_qr, name='booking_pass_qr'),
    path('<str:code>/payment/', views.payment_process, name='payment_process'),
    path('<str:code>/pay/qr/', views.booking_payment_qr, name='booking_payment_qr'),
    path('<str:code>/pay/', views.booking_payment, name='booking_payment'),
    path('<str:code>/', views.booking_detail, name='booking_detail'),
    path('<str:code>/success/', views.booking_success, name='booking_success'),
    path('<str:code>/checkin/', views.booking_checkin, name='booking_checkin'),
    path('<str:code>/addons/', views.booking_addons, name='booking_addons'),
    path('<str:code>/extend/', views.booking_extend, name='booking_extend'),
    path('<str:code>/pay-desk/', views.booking_pay_desk, name='booking_pay_desk'),

    path('<str:code>/review/', views.booking_review, name='booking_review'),
    path('<str:code>/cancel/', views.booking_cancel, name='booking_cancel'),
]
