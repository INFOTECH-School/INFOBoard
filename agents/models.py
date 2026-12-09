"""
Osobiste tokeny API, ktorymi agenci (np. Claude przez MCP) dzialaja w imieniu uzytkownika.

Format tokenu: ``ib_<prefiks 8 znakow>_<sekret>``. W bazie trzymamy tylko prefiks (do pokazania
uzytkownikowi) i SHA-256 calego tokenu. Token ma 256 bitow losowosci, wiec skrot bez soli
jest bezpieczny i pozwala wyszukiwac token po indeksie.
"""
import hashlib
import secrets
import string
from datetime import timedelta
from typing import Optional, Tuple

from django.conf import settings
from django.db import models
from django.utils import timezone

TOKEN_PREFIX = 'ib_'
PREFIX_ALPHABET = string.ascii_lowercase + string.digits
LAST_USED_RESOLUTION = timedelta(minutes=1)


class TokenLimitExceeded(Exception):
    pass


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


class AgentToken(models.Model):
    MAX_ACTIVE_PER_USER = 10

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='agent_tokens')
    name = models.CharField('nazwa', max_length=60)
    prefix = models.CharField(max_length=8, editable=False)
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'token API'
        verbose_name_plural = 'tokeny API'

    def __str__(self):
        return f'{self.name} ({self.display_prefix}…) - {self.user}'

    @property
    def display_prefix(self) -> str:
        return f'{TOKEN_PREFIX}{self.prefix}'

    @property
    def is_active(self) -> bool:
        return self.revoked_at is None

    @classmethod
    def active_for(cls, user):
        return cls.objects.filter(user=user, revoked_at__isnull=True)

    @classmethod
    def issue(cls, user, name: str) -> Tuple['AgentToken', str]:
        """
        Tworzy token. Zwraca obiekt i pelna wartosc tokenu (do pokazania tylko raz).

        :raises TokenLimitExceeded: gdy uzytkownik ma juz MAX_ACTIVE_PER_USER aktywnych tokenow
        """
        if cls.active_for(user).count() >= cls.MAX_ACTIVE_PER_USER:
            raise TokenLimitExceeded()
        prefix = ''.join(secrets.choice(PREFIX_ALPHABET) for _ in range(8))
        raw = f'{TOKEN_PREFIX}{prefix}_{secrets.token_urlsafe(32)}'
        token = cls.objects.create(user=user, name=name.strip()[:60] or 'Token', prefix=prefix,
                                   token_hash=hash_token(raw))
        return token, raw

    @classmethod
    def authenticate(cls, raw: Optional[str]) -> Optional['AgentToken']:
        """Aktywny token o tej wartosci albo None. Odnotowuje uzycie (najwyzej raz na minute)."""
        if not raw or not raw.startswith(TOKEN_PREFIX):
            return None
        token = cls.objects.select_related('user').filter(
            token_hash=hash_token(raw), revoked_at__isnull=True, user__is_active=True).first()
        if token is not None:
            token.touch()
        return token

    def touch(self):
        now = timezone.now()
        if self.last_used_at is None or now - self.last_used_at >= LAST_USED_RESOLUTION:
            self.last_used_at = now
            AgentToken.objects.filter(pk=self.pk).update(last_used_at=now)

    def revoke(self):
        if self.revoked_at is None:
            self.revoked_at = timezone.now()
            self.save(update_fields=['revoked_at'])
