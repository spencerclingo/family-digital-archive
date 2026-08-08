from fastapi import FastAPI

app = FastAPI(title="Family Digital Archive Backend")

@app.get("/")
def root() -> dict:
    return {"status": "ok", "message": "Family Digital Archive backend is running."}
