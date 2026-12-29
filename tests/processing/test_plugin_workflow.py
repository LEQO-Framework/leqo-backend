import asyncio
import re
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import parse_qsl, quote_plus

import pytest

from app.enricher import Enricher
from app.model.CompileRequest import CompileRequest
from app.transformation_manager import WorkflowProcessor
from app.transformation_manager.frontend_graph import FrontendGraph

BPMN = "{http://www.omg.org/spec/BPMN/20100524/MODEL}"
CAMUNDA = "{http://camunda.org/schema/1.0/bpmn}"

PLUGINS_URL = "http://${ipAdress}:${pluginPort}/plugins"
POINTS_URL = "http://localhost:9090/points.csv?a=1&b=2"

K_MEANS = {
    "node": {"pluginName": "Classical Clustering", "clusteringAlgorithm": "k-means"},
    "inputs": {
        "entityPointsUrl": POINTS_URL,
        "numberOfClusters": 4,
        "maxIterations": 50,
        "relativeResidual": 2.5,
    },
}
K_MEDOIDS = {
    "node": {
        "pluginName": "Classical Clustering",
        "clusteringAlgorithm": "k-medoids",
        "initEnum": "heuristic",
        "algorithmEnum": "alternate",
    },
    "inputs": {
        "entityPointsUrl": POINTS_URL,
        "numberOfClusters": 4,
        "maxIterations": 50,
    },
}
OPTICS = {
    "node": {
        "pluginName": "Classical Clustering",
        "clusteringAlgorithm": "optics",
        "methodEnum": "dbscan",
        "algorithmEnum": "kd_tree",
        "metricEnum": "manhattan",
    },
    "inputs": {
        "entityPointsUrl": POINTS_URL,
        "minClusterSize": 6,
        "leafSize": 20,
        "minSteepness": 0.1,
        "minSamples": 3,
        "maxDistance": 7.5,
        "epsilon": 1.5,
    },
}
QUANTUM_K_MEANS = {
    "node": {
        "pluginName": "Quantum Clustering",
        "clusteringAlgorithm": "k-means",
        "variant": "positive_correlation",
    },
    "inputs": {
        "entityPointsUrl": POINTS_URL,
        "numberOfClusters": 4,
        "maxIterations": 50,
        "tolerance": 2.5,
    },
}


def _request(node: dict[str, Any], inputs: dict[str, Any]) -> CompileRequest:
    """Model with one plugin node, each input is connected to a data type node."""
    literal_types = {str: "file", int: "int", float: "float"}
    literals = [
        {"id": name, "type": literal_types[type(value)], "value": value}
        for name, value in inputs.items()
    ]
    plugin = {
        "id": "ml",
        "type": "plugin",
        "inputs": [{"parameter": name} for name in inputs],
        **node,
    }
    return CompileRequest.model_validate(
        {
            "metadata": {
                "version": "1.0.0",
                "name": "plugin",
                "description": "",
                "author": "",
            },
            "compilation_target": "workflow",
            "nodes": [*literals, plugin],
            "edges": [
                {"source": [name, 0], "target": ["ml", index]}
                for index, name in enumerate(inputs)
            ],
        }
    )


def _workflow(node: dict[str, Any], inputs: dict[str, Any]) -> ET.Element:
    request = _request(node, inputs)
    graph = FrontendGraph.create(request.nodes, request.edges)
    processor = WorkflowProcessor(
        Enricher(), graph, request.metadata, result="", original_request=request
    )
    bpmn = asyncio.run(processor.process())
    assert bpmn
    return ET.fromstring(bpmn)


def _form_body(script: str) -> dict[str, str]:
    """Form body that the Groovy payload script creates."""
    variables = dict(re.findall(r"^def (\w+) = (.+)$", script, re.MULTILINE))
    fallbacks = re.findall(r"if \((\w+) == null .*\{\n\s+\1 = (.+)\n\}", script)
    for name, fallback in fallbacks:
        if variables[name] == "null":
            variables[name] = fallback

    def evaluate(match: re.Match[str]) -> str:
        if match[1] == "URLEncoder.encode(uri, 'UTF-8')":
            return quote_plus(variables["uri"].strip('"'))
        return variables[match[1]]

    data = re.search(r"def data = \[\n(.*?)\n\]", script, re.DOTALL)
    assert data is not None
    entries = re.findall(r'^\s*"(.*)",$', data[1], re.MULTILINE)
    body = "&".join(re.sub(r"\$\{(.+?)\}", evaluate, entry) for entry in entries)
    fields = parse_qsl(body, keep_blank_values=True, strict_parsing=True)
    assert len(dict(fields)) == len(fields), "duplicate form field"
    return dict(fields)


def _plugin_call(root: ET.Element) -> tuple[str | None, dict[str, str]]:
    """URL and form body of the service task that calls the plugin."""
    task = root.find(f".//{BPMN}serviceTask[@id='Task_ml_call_plugin']")
    assert task is not None
    inputs = {p.get("name"): p for p in task.iter(f"{CAMUNDA}inputParameter")}
    assert inputs["method"].text == "POST"
    headers = {e.get("key"): e.text for e in inputs["headers"].iter(f"{CAMUNDA}entry")}
    assert headers["Content-Type"] == "application/x-www-form-urlencoded"
    script = inputs["payload"].findtext(f"{CAMUNDA}script")
    assert script is not None
    return inputs["url"].text, _form_body(script)


@pytest.mark.parametrize(
    ("model", "plugin", "body"),
    [
        pytest.param(
            K_MEANS,
            "classical-k-means@v0-1-1",
            {
                "entityPointsUrl": POINTS_URL,
                "numClusters": "4",
                "maxiter": "50",
                "relativeResidual": "2.5",
                "visualize": "true",
            },
            id="k-means",
        ),
        pytest.param(
            K_MEDOIDS,
            "classical-k-medoids@v0-1-1",
            {
                "entityPointsUrl": POINTS_URL,
                "numClusters": "4",
                "maxiter": "50",
                "initEnum": "heuristic",
                "methodEnum": "alternate",
                "visualize": "true",
            },
            id="k-medoids",
        ),
        pytest.param(
            OPTICS,
            "optics@v0-1-1",
            {
                "entityPointsUrl": POINTS_URL,
                "methodEnum": "dbscan",
                "minSamples": "3",
                "maxEpsilon": "7.5",
                "epsilon": "1.5",
                "xi": "0.1",
                "minClusterSize": "6",
                "algorithmEnum": "kd_tree",
                "leafSize": "20",
                "metricEnum": "manhattan",
                "minkowskiP": "2",
                "visualize": "true",
            },
            id="optics",
        ),
        pytest.param(
            QUANTUM_K_MEANS,
            "quantum-k-means@v0-2-1",
            {
                "entityPointsUrl": POINTS_URL,
                "clustersCnt": "4",
                "variant": "positive_correlation",
                "tol": "2.5",
                "maxRuns": "50",
                "backend": "aer_statevector_simulator",
                "shots": "1024",
                "ibmqToken": "***",
                "customBackend": "",
                "visualize": "true",
            },
            id="quantum-k-means",
        ),
    ],
)
def test_plugin_call_with_all_options(
    model: dict[str, Any], plugin: str, body: dict[str, str]
) -> None:
    url, actual_body = _plugin_call(_workflow(**model))
    assert url == f"{PLUGINS_URL}/{plugin}/process/"
    assert actual_body == body
