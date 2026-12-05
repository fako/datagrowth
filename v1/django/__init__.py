try:
    import django
except ImportError as exc:
    raise ImportError('datagrowth.django needs Django. Add "Django>=5.2" to the requirements of your project.') from exc

if django.VERSION < (5, 2):
    raise ImportError(f"datagrowth.django needs Django>=5.2, but found Django {django.get_version()}.")
