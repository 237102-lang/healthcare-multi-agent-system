import os
from pathlib import Path
from dotenv import load_dotenv
from sqlalchemy import create_engine, URL

load_dotenv(
    Path(__file__).with_name(".env"),
    interpolate=False
)

DATABASE_URL = URL.create(
    drivername="postgresql+psycopg",
    username=os.environ["DB_USER"],
    password=os.environ["DB_PASSWORD"],
    host=os.environ["DB_HOST"],
    port=int(os.environ["DB_PORT"]),
    database=os.environ["DB_NAME"]
)

engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True
)