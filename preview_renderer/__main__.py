import asyncio
import logging
import sys

from preview_renderer import main

logging.basicConfig(level=logging.WARNING, stream=sys.stderr,
                    format="%(asctime)s %(name)s %(levelname)s %(message)s")
sys.exit(asyncio.run(main()))
