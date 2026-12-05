Development installation
========================

This describes how to set up a development environment to work on Datagrowth itself and run its test suites.
If you only want to *use* Datagrowth in your project, `pip install "datagrowth[django]"` is all you need (see [README.md](README.md)).


Requirements
------------

* Python 3.12, 3.13 or 3.14
* A PostgreSQL server for the Django test suite
  (MySQL and MariaDB are supported too, see `DJANGO_DEFAULT_DATABASE` below)
* System packages to build `mysqlclient` and `lxml`, which are part of the development requirements.
  On Debian/Ubuntu: `pkg-config`, `default-libmysqlclient-dev` (or `libmariadb-dev`), `libxml2-dev`, `libxslt1-dev` and `python3-dev`


Python environment
------------------

From the repository root:

```bash
python3.12 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

`requirements.txt` installs the Django, development and documentation requirements,
and installs the repository itself in editable mode with the Django extra (`-e .[django]`).


Working outside the sandbox (humans only)
-----------------------------------------

When you want to setup the system outside of an agent workspace, run this from the root of the project:

```
invoke install.services
```

It copies `tests/services/docker-compose.yml` to the root of the project, unless a `docker-compose.yml` exists there
already. Then it adds the docker compose service names to `/etc/hosts`, because the tests reach services by those
names, for example `tika:9998`. That step asks for your sudo password.

After setting up the repo like this you can bring up the `postgres` (the default), `mysql` and `mariadb` databases as well as `tika` with the standard:

```
docker compose up --build
```
