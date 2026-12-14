from django.contrib.auth.models import User
from django.db import models


class Floor(models.Model):
    number = models.IntegerField(unique=True, verbose_name="Номер этажа")
    title = models.CharField(max_length=100, verbose_name="Название этажа")

    class Meta:
        verbose_name = "Этаж"
        verbose_name_plural = "Этажи"
        ordering = ['number']

    def __str__(self):
        return f"{self.number} этаж ({self.title})"


class Amenity(models.Model):
    name = models.CharField(max_length=100, verbose_name="Название удобства")
    icon_class = models.CharField(
        max_length=100, 
        blank=True, 
        verbose_name="Иконка (CSS класс)", 
        help_text="Класс иконки Phosphor, например: ph ph-wifi-high"
    )

    class Meta:
        verbose_name = "Удобство"
        verbose_name_plural = "Удобства"
        ordering = ['name']

    def __str__(self):
        return self.name


class Room(models.Model):
    BOOKABLE_HOUSEKEEPING_STATUSES = ('clean', 'inspected')

    HOUSEKEEPING_CHOICES = [
        ('clean', 'Чисто'),
        ('dirty', 'Требует уборки'),
        ('inspected', 'Проверено менеджером'),
        ('out_of_service', 'Вне эксплуатации'),
    ]

    ROOM_TYPE_CHOICES = [
        ('economy', 'Эконом'),
        ('standard', 'Стандарт'),
        ('deluxe', 'Делюкс'),
        ('family', 'Семейный'),
        ('suite', 'Люкс'),
    ]
    floor = models.ForeignKey(
        Floor,
        on_delete=models.CASCADE,
        related_name='rooms',
        null=True,
        blank=True,
        verbose_name="Этаж"
    )
    room_number = models.CharField(
        max_length=10, blank=True, verbose_name="Номер комнаты", help_text="Например, 201"
    )
    title = models.CharField(max_length=200, verbose_name="Название номера")
    room_type = models.CharField(
        max_length=20, choices=ROOM_TYPE_CHOICES, default='standard', verbose_name="Тип номера",
        help_text="Влияет на размер номера на 3D-схеме и на сгенерированную 3D-модель",
    )
    description = models.TextField(verbose_name="Описание")
    image = models.ImageField(upload_to='rooms/', blank=True, null=True, verbose_name="Фото номера")
    price_per_night = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Цена за ночь ($)")
    capacity = models.IntegerField(default=2, verbose_name="Вместимость (чел)")
    
    amenities = models.ManyToManyField(Amenity, blank=True, related_name='rooms', verbose_name="Удобства")

    homebyme_embed_url = models.URLField(blank=True, null=True, verbose_name="Ссылка на 3D-тур HomeByMe")
    model_3d = models.FileField(upload_to='rooms_3d/', blank=True, null=True, verbose_name="3D-модель номера (.glb)")
    model_camera_orbit = models.CharField(
        max_length=60,
        blank=True,
        verbose_name="Начальный ракурс 3D модели",
        help_text="Формат model-viewer: «поворот наклон расстояние», например: 90deg 55deg auto. "
                  "Если задан, модель не вращается сама. Пусто — ракурс по умолчанию.",
    )
    is_active = models.BooleanField(default=True, verbose_name="Доступен для бронирования")
    housekeeping = models.CharField(
        max_length=20, choices=HOUSEKEEPING_CHOICES, default='clean', verbose_name="Статус уборки"
    )

    class Meta:
        verbose_name = "Номер"
        verbose_name_plural = "Номера"
        ordering = ('room_number', 'title')

    def __str__(self):
        return f"{self.display_number} · {self.title}"

    @property
    def display_number(self):
        return self.room_number or f"{self.pk:03d}"

    @property
    def has_generated_model(self):
        """Модель создана командой generate_room_models: номер в разрезе без передней стены."""
        return bool(self.model_3d) and self.model_3d.name.startswith('rooms_3d/room-')

    @property
    def is_bookable(self):
        return (
            self.is_active
            and self.housekeeping in self.BOOKABLE_HOUSEKEEPING_STATUSES
        )

    @property
    def average_rating(self):
        return self.reviews.filter(is_published=True).aggregate(avg=models.Avg('rating'))['avg']

    @property
    def reviews_count(self):
        return self.reviews.filter(is_published=True).count()


    def get_price_for_dates(self, check_in, check_out):
        from datetime import timedelta
        
        nights = (check_out - check_in).days
        if nights <= 0:
            return 0
            
        # Get all rates intersecting with the stay
        rates = list(self.seasonal_rates.filter(
            end_date__gte=check_in,
            start_date__lt=check_out
        ))
        
        total = 0
        current_date = check_in
        while current_date < check_out:
            applicable = next((r for r in rates if r.start_date <= current_date <= r.end_date), None)
            if applicable:
                total += applicable.price_per_night
            else:
                total += self.price_per_night
            current_date += timedelta(days=1)
            
        return total

    def is_free(self, check_in, check_out):
        """Свободен ли номер на выбранный период (учитываются активные брони)."""
        from django.apps import apps

        Booking = apps.get_model('bookings', 'Booking')
        return not Booking.overlapping(self, check_in, check_out).exists()

    def upcoming_bookings(self):
        from django.apps import apps
        from django.utils import timezone as tz

        Booking = apps.get_model('bookings', 'Booking')
        return (
            Booking.objects.filter(
                room=self,
                status__in=Booking.ACTIVE_STATUSES,
                check_out__gte=tz.localdate(),
            )
            .select_related('user')
            .order_by('check_in')
        )


class Review(models.Model):
    """Отзыв гостя о номере: одна оценка от одного пользователя на номер."""

    RATING_CHOICES = [(value, f"{value} из 5") for value in range(1, 6)]

    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name='reviews', verbose_name="Номер")
    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name='room_reviews', verbose_name="Гость"
    )
    rating = models.PositiveSmallIntegerField(choices=RATING_CHOICES, verbose_name="Оценка")
    comment = models.TextField(verbose_name="Отзыв")
    is_published = models.BooleanField(default=True, verbose_name="Опубликован")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Дата отзыва")

    class Meta:
        verbose_name = "Отзыв"
        verbose_name_plural = "Отзывы"
        ordering = ('-created_at',)
        constraints = [
            models.UniqueConstraint(fields=('room', 'user'), name='unique_review_per_guest'),
        ]

    def __str__(self):
        return f"{self.room.title} — {self.rating}/5 ({self.user})"

    @property
    def stars(self):
        return range(1, 6)


class SeasonalRate(models.Model):
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name='seasonal_rates', verbose_name="Номер")
    start_date = models.DateField(verbose_name="Начало периода")
    end_date = models.DateField(verbose_name="Конец периода")
    price_per_night = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Цена за ночь ($)")

    class Meta:
        verbose_name = "Сезонная цена"
        verbose_name_plural = "Сезонные цены"
        ordering = ['start_date']

    def __str__(self):
        return f"{self.room.title}: {self.start_date} - {self.end_date} (${self.price_per_night})"

    def clean(self):
        from django.core.exceptions import ValidationError
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValidationError("Дата начала не может быть позже даты конца.")

