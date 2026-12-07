"""Run three asynchronous HTTP jobs and save the resulting PDFs."""

import argparse
import asyncio
import configparser
from pathlib import Path

from ean8_service.client import ApiClient


async def demonstrate(client, account):
    examples = Path(__file__).resolve().parents[1] / "examples"
    output = Path("output/pdf")
    output.mkdir(parents=True, exist_ok=True)
    for name in ("01_single", "02_complete", "03_leading_zero"):
        argument = (examples / f"{name}.json").read_text(encoding="utf-8")
        result = await asyncio.wait_for(client.run_task(account, argument), 60)
        destination = output / f"api-{name}.pdf"
        destination.write_bytes(result)
        print(f"{name}: {destination} ({len(result)} bytes)")


def main():
    """Use credentials from the same configuration as the server."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config.ini")
    args = parser.parse_args()
    config = configparser.ConfigParser()
    loaded_files = config.read(args.config, encoding="utf-8")
    if not loaded_files:
        parser.error(
            f"configuration file '{args.config}' was not found; "
            "copy config.example.ini to config.ini",
        )
    if not config.has_section("server"):
        parser.error(
            f"configuration file '{args.config}' must contain [server]",
        )
    options = config["server"]
    client = ApiClient(
        f"http://{options['host']}:{options['port']}",
        options["username"], options["password"],
    )
    account = client.post_account_submit("127.0.0.1").findtext("uid")
    asyncio.run(demonstrate(client, account))


if __name__ == "__main__":
    main()
