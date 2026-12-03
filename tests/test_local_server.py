from aura.local_server import LocalModelServer
from aura.model_routing import ModelChoice


def test_local_server_runs_the_residency_hook_for_an_ollama_turn(settings):
    seen = []

    class Stub:
        def stop(self, reason):
            pass

        def prepare(self, choice, cancel=None):
            pass

    server = LocalModelServer(settings, before_prepare=lambda choice: seen.append(choice))
    server.llama = Stub()
    server.mlx = Stub()
    server.omlx = Stub()

    choice = ModelChoice("ollama", "new:latest")
    server.prepare(choice)

    assert seen == [choice]
