"""
Lightweight rate limiting using Django's cache framework.
Best-effort protection for abuse-prone endpoints (signup, password reset, export, search).
"""
from functools import wraps

from django.core.cache import cache
from django.http import HttpResponse


def _client_ip(request):
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR')
    if forwarded:
        return forwarded.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR', 'unknown')


def rate_limit(key_prefix, limit=10, period=3600, by_user=False):
    """
    Decorator: allow `limit` requests per `period` seconds for `key_prefix`.

    - Default: keyed by client IP.
    - by_user=True: keyed by authenticated user id when available, else IP.
    Returns 429 when exceeded.
    """
    def decorator(view_func):
        @wraps(view_func)
        def wrapped(request, *args, **kwargs):
            if by_user and getattr(request, 'user', None) is not None and request.user.is_authenticated:
                identity = f'user:{request.user.pk}'
            else:
                identity = f'ip:{_client_ip(request)}'
            cache_key = f'ratelimit:{key_prefix}:{identity}'
            count = cache.get(cache_key, 0)
            if count >= limit:
                return HttpResponse(
                    'Too many requests. Please wait and try again later.',
                    status=429,
                    content_type='text/plain',
                )
            cache.set(cache_key, count + 1, timeout=period)
            return view_func(request, *args, **kwargs)
        return wrapped
    return decorator