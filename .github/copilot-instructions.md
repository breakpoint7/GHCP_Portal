# Project Guidelines

## Overview

This is a web application built with Python and FastAPI. See [docs/architecture.md](../docs/architecture.md) for the full system architecture, component breakdown, data flows, and project structure.

## Code Style

- Use Python 3.11+ features and type hints for all function signatures
- Follow PEP 8 naming conventions: `snake_case` for functions/variables, `PascalCase` for classes
- Use `async def` for route handlers and I/O-bound operations
- Prefer Pydantic models for request/response validation

## Architecture

- Use FastAPI routers to organize endpoints by domain
- Keep business logic in service modules, not in route handlers
- Use dependency injection via FastAPI's `Depends()` for shared resources

## Build and Test

- Install dependencies: `pip install -r requirements.txt`
- Run the app: `uvicorn app.main:app --reload`
- Run tests: `pytest`

## Conventions

- Define API models in dedicated `schemas.py` files
- Use `HTTPException` for error responses with appropriate status codes
- Environment-specific config via environment variables or `.env` files
