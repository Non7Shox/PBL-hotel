class StaffSubdomainMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        host = request.get_host().split(':')[0].lower()
        if host.startswith('staff.'):
            request.urlconf = 'pbl_hotel.urls_staff'
        return self.get_response(request)
