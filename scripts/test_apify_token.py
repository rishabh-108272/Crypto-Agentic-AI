import os
import sys
from dotenv import load_dotenv
from apify_client import ApifyClient

# Load .env file
load_dotenv()

token = os.getenv("APIFY_API_TOKEN")
if not token:
    print("ERROR: APIFY_API_TOKEN is not set in .env file.")
    sys.exit(1)

# Mask token for security
masked_token = token[:10] + "..." if len(token) > 10 else token
print(f"Testing Apify token: {masked_token}")
client = ApifyClient(token)

try:
    user_info = client.user().get()
    print("\n[SUCCESS] Apify token is valid and active!")
    print(f"User ID:    {getattr(user_info, 'id', 'N/A')}")
    print(f"Username:   {getattr(user_info, 'username', 'N/A')}")
    print(f"Email:      {getattr(user_info, 'email', 'N/A')}")
except Exception as e:
    print("\n[ERROR] Apify token validation failed!")
    print(f"Details: {e}")
    sys.exit(1)
