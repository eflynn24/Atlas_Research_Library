from __future__ import annotations

import os
from pathlib import Path


def serve_ui(root: str | Path = "data", host: str = "127.0.0.1", port: int = 8765) -> None:
    """Launch the local FastAPI-backed library interface."""
    data_root = Path(root).expanduser().resolve()
    os.environ["LIBGEN_DATA_ROOT"] = str(data_root)
    import uvicorn

    print(f"Research Library: http://{host}:{port}/")
    print(f"Metadata workspace: {data_root}")
    print("Documents are not downloaded by the library UI.")
    uvicorn.run("src.api.app:app", host=host, port=port, log_level="info")
