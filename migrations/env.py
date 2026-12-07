import os

from alembic import context
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import make_url

if context.is_offline_mode():
    context.configure(dialect_name="postgresql", literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    url = make_url(os.environ["DATABASE_URL_DIRECT"]).set(
        drivername="postgresql+psycopg"
    )
    engine = create_engine(url, poolclass=pool.NullPool, hide_parameters=True)
    try:
        with engine.connect() as connection:
            context.configure(connection=connection)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()
