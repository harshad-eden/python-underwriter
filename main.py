from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.routers import businesses, sessions, calculate, products, quotes

app = FastAPI(
    title="Eden Care Underwriting API",
    description="Backend for the underwriting quote workflow",
    version="0.1.0",
)

# Allow the Next.js frontend to call this API
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(businesses.router)
app.include_router(sessions.router)
app.include_router(calculate.router)
app.include_router(products.router)
app.include_router(quotes.router)


@app.get("/health")
def health():
    return {"status": "ok"}
