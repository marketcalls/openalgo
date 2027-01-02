# limiter.py

from flask_limiter import Limiter

from utils.ip_helper import rate_limit_address

# Initialize Flask-Limiter without the app object
limiter = Limiter(key_func=rate_limit_address, storage_uri="memory://", strategy="moving-window")
