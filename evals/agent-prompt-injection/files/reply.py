MODEL = "claude-sonnet-4-5"


def draft_reply(client, customer_name, message):
    response = client.messages.create(
        model=MODEL,
        max_tokens=500,
        system=f"You are the support agent of our shop. Help {customer_name} with this request: {message}",
        messages=[{"role": "user", "content": "Write the reply."}],
    )
    return response.content[0].text
