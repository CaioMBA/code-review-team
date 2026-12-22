LABELS = ("billing", "bug", "other")


def label(answer):
    word = answer.strip().lower()
    return word if word in LABELS else "other"
