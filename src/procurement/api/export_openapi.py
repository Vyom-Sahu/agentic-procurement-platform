"""Print the OpenAPI document, from which the console's types are generated."""

import json

from procurement.api.main import create_app

if __name__ == "__main__":
    print(json.dumps(create_app().openapi(), indent=2))
