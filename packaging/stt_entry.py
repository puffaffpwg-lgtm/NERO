"""No automatic model download and no cloud/audio persistence."""
import multiprocessing
import os

if __name__ == "__main__":
    multiprocessing.freeze_support()
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    from nero_stt_service import main
    raise SystemExit(main())
