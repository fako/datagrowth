CHANGELOG
=========

This file keeps track of changes in the Datagrowth v1 bundle that affect projects using it.
Under each bundle version you'll find the Datagrowth package version it ships with.


1.0.3 (datagrowth 0.22.3)
-------------------------

* ``SessionResource.success`` and ``SessionResource.content`` no longer require a valid session.
  They return the ``success`` and ``content`` of the main Resource, also when the session or its session steps have expired.
  For instance a stored ``SessionResource`` that gets loaded after its login expired still gives access to its content.
  Previously these properties raised ``DGSessionNotReady`` or ``DGSessionNotCompleted``.
* Both ``BeautifulSoup`` and ``lxml`` are now dependencies of the bundle, because they are needed for correct HTML content parsing.
