# Database connection and session setup
import os
from dotenv import load_dotenv
from psycopg_pool import ConnectionPool

load_dotenv()

DSN = (
    f"host={os.getenv('DB_HOST', 'localhost')} "
    f"port={os.getenv('DB_PORT', '5432')} "
    f"dbname={os.getenv('DB_NAME')} "
    f"user={os.getenv('DB_USER')} "
    f"password={os.getenv('DB_PASSWORD')}"
)

pool = ConnectionPool(DSN, min_size=1, max_size=10, open=False)