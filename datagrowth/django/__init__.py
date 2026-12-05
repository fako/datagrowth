try:
    import django
except ImportError as exc:
    raise ImportError('datagrowth.django needs Django. Install it with: pip install "datagrowth[django]"') from exc

if django.VERSION < (5, 2):
    raise ImportError(f"datagrowth.django needs Django>=5.2, but found Django {django.get_version()}.")
