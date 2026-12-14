from django.contrib import admin
from django.urls import path, include
from django.views.generic import TemplateView
from django.conf import settings
from django.conf.urls.static import static
from bookings.views import apple_pay_domain_association

urlpatterns = [
    path('django-admin/', admin.site.urls),
    path('admin/', include('staff.panel_urls')),
    path(
        '.well-known/apple-developer-merchantid-domain-association',
        apple_pay_domain_association,
        name='apple_pay_domain_association',
    ),
    path('accounts/', include('accounts.urls')),
    path('bookings/', include('bookings.urls')),
    path('panel/', include('staff.panel_urls', namespace='legacy_panel')),
    path('staff/', include('staff.urls')),
    path('privacy/', TemplateView.as_view(template_name='pages/privacy.html'), name='privacy'),
    path('terms/', TemplateView.as_view(template_name='pages/terms.html'), name='terms'),
    path('', include('rooms.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
