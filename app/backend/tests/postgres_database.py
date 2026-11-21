"""Disposable PostgreSQL databases; never seed/reset the supplied control database."""
from contextlib import contextmanager
import uuid

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url


def control_url(value):
    url = make_url(value)
    if url.get_backend_name() != 'postgresql' or url.database != 'choukai_test_control':
        raise ValueError('PostgreSQL tests require an explicit choukai_test_control database')
    return url.set(drivername='postgresql+psycopg')


@contextmanager
def disposable_postgres(value):
    url = control_url(value)
    control = create_engine(url, isolation_level='AUTOCOMMIT')
    name = 'choukai_test_' + uuid.uuid4().hex
    created = False
    target = None
    try:
        with control.connect() as connection:
            if connection.dialect.server_version_info < (15,):
                raise RuntimeError('PostgreSQL 15+ is required')
            connection.exec_driver_sql(f'CREATE DATABASE "{name}"')
            created = True
        target_url = url.set(database=name).update_query_dict(
            {'options': '-c statement_timeout=15000 -c lock_timeout=10000'})
        target = create_engine(target_url, pool_pre_ping=True)
        yield target
    finally:
        if target is not None:
            target.dispose()
        if created:
            with control.connect() as connection:
                connection.exec_driver_sql(f'DROP DATABASE "{name}" WITH (FORCE)')
        control.dispose()
