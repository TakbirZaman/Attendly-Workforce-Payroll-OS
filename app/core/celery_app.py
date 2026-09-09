"""Stub celery app - enough for @celery_app.task decorator to work without Redis/broker."""

class _DummyCelery:
    def task(self, *args, **kwargs):
        def decorator(fn):
            # attach retry method for bind=True tasks
            fn.retry = lambda *a, **kw: None
            # make .delay / .apply_async no-ops
            fn.delay = lambda *a, **kw: None
            fn.apply_async = lambda *a, **kw: None
            return fn
        return decorator

celery_app = _DummyCelery()
