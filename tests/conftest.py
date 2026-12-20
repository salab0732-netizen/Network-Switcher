import os, sys, types, importlib.util, tempfile, pathlib
import pytest

REPO = pathlib.Path(os.environ.get("NS_REPO", pathlib.Path(__file__).resolve().parent.parent))

def _stub_ctk():
    m = types.ModuleType("customtkinter")
    class _W:
        def __init__(self, *a, **k): pass
        def __getattr__(self, n): return lambda *a, **k: None
    for n in ("CTk", "CTkFrame", "CTkLabel", "CTkButton", "CTkProgressBar", "CTkComboBox",
              "CTkEntry", "CTkSwitch", "CTkTextbox", "CTkImage", "CTkFont"):
        setattr(m, n, type(n, (_W,), {}))
    m.set_appearance_mode = lambda *a, **k: None
    return m

@pytest.fixture(scope="session")
def ns(tmp_path_factory):
    home = tmp_path_factory.mktemp("home")
    os.environ["HOME"] = str(home)
    sys.modules["customtkinter"] = _stub_ctk()
    spec = importlib.util.spec_from_file_location("netswitch", REPO / "netswitch.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
