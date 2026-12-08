"""Fixed route values for isolated shipping UI/recommendation tests, not production data."""
import json
from pathlib import Path

REFERENCE = json.loads((Path(__file__).parent / 'fixtures/shipping_p90_reference.json').read_text(encoding='utf-8'))
