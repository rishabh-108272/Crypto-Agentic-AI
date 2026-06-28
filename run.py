import uvicorn
from config import settings

if __name__ == "__main__":
    print(f"Starting server on {settings.HOST}:{settings.PORT}...")
    uvicorn.run(
        "main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=True
    )
