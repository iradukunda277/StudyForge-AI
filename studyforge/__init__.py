"""StudyForge AI learning workspace. Environment variables override local .env."""
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent/'.env', override=False)
