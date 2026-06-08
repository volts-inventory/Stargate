"""A toy provider used by the test suite to exercise --provider plug-in loading."""


class FakeProvider:
    def __init__(self, cfg):
        self.cfg = cfg
        self.calls = []
        self.transcribe_calls = []

    def transcribe(self, image_paths):
        paths = list(image_paths)
        self.transcribe_calls.append(paths)
        return f"transcript of {len(paths)} page(s)"

    def title_for(self, text, prompt_template):
        self.calls.append((text, prompt_template))
        return f"Fake Title for {text[:8]}"


def build(cfg):
    return FakeProvider(cfg)
