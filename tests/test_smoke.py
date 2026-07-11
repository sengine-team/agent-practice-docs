from importlib.metadata import version

import docgraph


def test_package_imports():
    # __version__ must reflect the installed distribution (pyproject), not a hardcoded literal.
    assert docgraph.__version__ == version("docgraph-mcp")
    assert docgraph.__version__ and docgraph.__version__[0].isdigit()
