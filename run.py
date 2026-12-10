import os
import uvicorn

if __name__ == "__main__":
    uvicorn.run("app.main:app", host=os.environ.get("WEB_HOST", "0.0.0.0"),
                port=int(os.environ.get("WEB_PORT", "8790")), log_level="warning")
