import os


def message(title):
    return {"text": f"New pull request: {title}"}


def send(title):
    import requests

    response = requests.post(os.environ["CHAT_WEBHOOK_URL"], json=message(title), timeout=10)
    response.raise_for_status()
