from datetime import datetime
import logging
import logging.config
import os
from pathlib import Path
import yaml

INTERNAL_CONFIG_DIR = Path(__file__).resolve().parent


def get_external_config_path() -> Path:
    """Resolves config path using priority order:

    1. LOG_CONFIG_PATH env variable
    2. Local/Working Directory config/logging_config.yaml
    3. Bundled internal config/logging_config.yaml
    """
    env_path = os.getenv("LOG_CONFIG_PATH")
    if env_path:
        return Path(env_path)

    cwd = Path.cwd()
    candidate_paths = [
        cwd / "config" / "logging_config.yaml",
        cwd / "learning_platform/config/logging_config.yaml",
        cwd / "logging_config.yaml",
        Path("/etc/learning_platform/config/logging_config.yaml"), # Standard Linux config path
    ]

    for path in candidate_paths:
        if path.exists():
            return path

    return INTERNAL_CONFIG_DIR / "logging_config.yaml"


def init_logging(config_path: str | Path | None = None) -> None:
    """Initializes app-wide logging with dynamic directory and date-stamped file

    names.
    """
    resolved_path = Path(config_path) if config_path else get_external_config_path()

    if resolved_path.exists():
        try:
            with open(resolved_path, "r", encoding="utf-8") as f:
                config = yaml.safe_load(f)

            # 1. Resolve target log directory (defaults to ./logs)
            log_dir_str = os.getenv("LOG_DIR", "logs")
            log_dir = Path(log_dir_str).resolve()
            log_dir.mkdir(parents=True, exist_ok=True)

            # 2. Build date-stamped filename: lp_MMDDYYYY.log
            date_str = datetime.now().strftime("%m%d%Y")
            dynamic_filename = f"lp_{date_str}.log"
            full_log_path = log_dir / dynamic_filename

            # 3. Inject path into all file handlers
            handlers = config.get("handlers", {})
            for handler in handlers.values():
                if "filename" in handler:
                    handler["filename"] = str(full_log_path)

            # 4. Apply configuration
            logging.config.dictConfig(config)
            logging.info(f"Logging initialized. Output target: {full_log_path}")
            return
        except Exception as e:
            logging.error(f"Failed to load logging config from {resolved_path}: {e}")

    # Fallback if config is unreadable or missing
    logging.basicConfig(level=logging.INFO)
    logging.warning(f"Using basicConfig fallback. Could not load: {resolved_path}")


### To implement a customer file name handler
import re
from logging.handlers import RotatingFileHandler

class CustomSuffixRotatingFileHandler(RotatingFileHandler):
    def rotation_filename(self, default_name: str) -> str:
        """
        Transforms 'lp_08152026.log.1' into 'lp_08152026_1.log'
        """
        # Match 'filename.log.N'
        match = re.match(r"^(.+)\.log\.(\d+)$", default_name)
        if match:
            base_name, seq = match.groups()
            return f"{base_name}_{seq}.log"
        return default_name