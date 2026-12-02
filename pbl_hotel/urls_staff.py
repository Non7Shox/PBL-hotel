from django.conf import settings
from django.contrib import admin
from django.contrib.auth.views import LogoutView
from django.urls import include, path, re_path
from django.views.generic import RedirectView, TemplateView
from django.views.static import serve
from accounts.views import StaffLoginView

urlpatterns = [
    path('admin/', admin.site.urls),
        path('accounts/login/', RedirectView.as_view(url='/login/', permanent=False)),
    path('login/', StaffLoginView.as_view(), name='staff_portal_login'),
    path('logout/', LogoutView.as_view(next_page='/login/'), name='staff_portal_logout'),
    path('privacy/', TemplateView.as_view(template_name='pages/privacy.html'), name='privacy'),
    path('terms/', TemplateView.as_view(template_name='pages/terms.html'), name='terms'),
    path('accounts/', include('accounts.urls')),
    path('bookings/', include('bookings.urls')),
    path('panel/', include('staff.panel_urls')),
    path('', include('staff.urls')),
    path('rooms/', include('rooms.urls')),
    re_path(r'^media/(?P<path>.*)$', serve, {'document_root': settings.MEDIA_ROOT}),
]
