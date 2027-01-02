import asyncio
import re
import xml.etree.ElementTree as ET
from http import HTTPStatus
from typing import Any

import pytest
from pydantic import ValidationError
from starlette.testclient import TestClient

from app.enricher import Enricher
from app.main import app
from app.model.CompileRequest import CompileRequest
from app.services import get_settings
from app.transformation_manager import WorkflowProcessor
from app.transformation_manager.bpmn_builder import BpmnBuilder
from app.transformation_manager.frontend_graph import FrontendGraph
from app.transformation_manager.utils import ProcessingException

BPMN = "{http://www.omg.org/spec/BPMN/20100524/MODEL}"
BPMNDI = "{http://www.omg.org/spec/BPMN/20100524/DI}"
CAMUNDA = "{http://camunda.org/schema/1.0/bpmn}"
DC = "{http://www.omg.org/spec/DD/20100524/DC}"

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
        "metricEnum": "minkowski",
        "minkowskiP": 3,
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
SVM = {
    "node": {
        "pluginName": "Support Vector Machine",
        "parameters": {
            "kernelEnum": "pauli_kernel",
            "regularizationC": 0.5,
            "degree": 2,
            "dataMapsEnum": "suzuki_kernel8",
            "entanglementPattern": "linear",
            "paulis": "Z,XX",
            "reps": 1,
            "shots": 100,
            "backend": "aer_qasm_simulator",
        },
    },
    "inputs": {
        "trainingDataUrl": POINTS_URL,
        "trainingLabelsUrl": f"{POINTS_URL}&labels",
        "testDataUrl": f"{POINTS_URL}&test",
        "testLabelsUrl": f"{POINTS_URL}&test_labels",
    },
}
SVM_FILES = {
    "trainPointsUrl": POINTS_URL,
    "trainLabelPointsUrl": f"{POINTS_URL}&labels",
    "testPointsUrl": f"{POINTS_URL}&test",
    "testLabelPointsUrl": f"{POINTS_URL}&test_labels",
    "trainKernelUrl": "",
    "testKernelUrl": "",
}
DATA_FILES = {
    key: value for key, value in SVM_FILES.items() if not key.endswith("KernelUrl")
}
QUANTUM_NETWORK = {
    "node": {
        "pluginName": "Quantum Neural Network",
        "parameters": {
            "epochs": 3,
            "optimizer": "adamW",
            "lr": 0.01,
            "batchSize": 4,
            "weightInit": "zero",
            "randomlyShuffle": False,
            "nQubits": 2,
            "qDepth": 1,
            "preprocessLayers": "4,3",
            "postprocessLayers": "3",
            "weightsToWiggle": 1,
            "diffMethod": "parameter_shift",
            "device": "aer_qasm_simulator",
            "shots": 100,
        },
    },
    "inputs": SVM["inputs"],
}
NETWORK = {
    "node": {
        "pluginName": "Neural Network",
        "parameters": {
            "epochs": 3,
            "optimizer": "adamW",
            "lr": 0.01,
            "batchSize": 4,
            "weightInit": "zero",
            "randomlyShuffle": False,
            "hiddenLayers": "16,8",
        },
    },
    "inputs": SVM["inputs"],
}
NEAREST_NEIGHBOURS = {
    "node": {
        "pluginName": "Quantum K-Nearest Neighbours",
        "parameters": {
            "k": 3,
            "variant": "basheer_hamming_qknn",
            "expItr": 5,
            "slack": 0.1,
            "minimizeQubitCount": True,
            "backend": "aer_qasm_simulator",
            "shots": 100,
        },
    },
    "inputs": SVM["inputs"],
}
PARZEN_WINDOWS = {
    "node": {
        "pluginName": "Quantum Parzen Windows",
        "parameters": {
            "windowSize": 2,
            "minimizeQubitCount": True,
            "backend": "aer_qasm_simulator",
            "shots": 100,
        },
    },
    "inputs": SVM["inputs"],
}
KERNEL_ESTIMATOR = {
    "node": {
        "pluginName": "Quantum Kernel Estimator",
        "parameters": {
            "kernel": "pauli_feature_map",
            "entanglementPattern": "linear",
            "nQbits": 3,
            "paulis": "Z,XX",
            "reps": 1,
            "shots": 100,
            "backend": "aer_qasm_simulator",
        },
    },
    "inputs": {"entityPointsUrl": POINTS_URL},
}
CLASSIFIER = {
    "node": {
        "pluginName": "Variational Quantum Classifier",
        "parameters": {
            "featureMap": "pauli_feature_map",
            "entanglementPatternFeatureMap": "linear",
            "repsFeatureMap": 1,
            "paulis": "Z,XX",
            "vqcAnsatz": "efficient_su2",
            "entanglementPatternAnsatz": "circular",
            "repsAnsatz": 3,
            "optimizer": "spsa",
            "maxitr": 20,
            "shots": 100,
            "backend": "aer_qasm_simulator",
        },
    },
    "inputs": SVM["inputs"],
}
CLASSIFIER_FILES = {
    "trainDataUrl": POINTS_URL,
    "trainLabelsUrl": f"{POINTS_URL}&labels",
    "testDataUrl": f"{POINTS_URL}&test",
    "testLabelsUrl": f"{POINTS_URL}&test_labels",
}
AUTOENCODER = {
    "node": {
        "pluginName": "Hybrid Autoencoder",
        "parameters": {
            "numberOfQubits": 4,
            "embeddingSize": 3,
            "qnnName": "qnn1",
            "trainingSteps": 10,
            "backend": "aer_qasm_simulator",
            "shots": 50,
        },
    },
    "inputs": {
        "trainingPointsUrl": POINTS_URL,
        "testPointsUrl": f"{POINTS_URL}&test",
    },
}
UNUSED_QUANTUM_FIELDS = {
    "nQubits": "1",
    "qDepth": "1",
    "weightsToWiggle": "0",
    "diffMethod": "best",
    "device": "pennylane_default_qubit",
    "shots": "1",
}


def _request(node: dict[str, Any], inputs: dict[str, Any]) -> CompileRequest:
    """Model with one plugin node, each input is connected to a data type node."""
    literal_types = {str: "int", int: "int", float: "float"}  # text is a placeholder
    literals = [
        {
            "id": name,
            "type": "file" if name.endswith("Url") else literal_types[type(value)],
            "value": value,
        }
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


def _form_body(script: str, variables: dict[str, Any] | None = None) -> dict[str, str]:
    """Form body that the Groovy payload script creates."""

    def evaluate(expression: str) -> Any:
        if expression == "null":
            return None
        if name := re.fullmatch(r"execution\.getVariable\((.+)\)", expression):
            return (variables or {}).get(evaluate(name[1]))
        text = re.fullmatch(r"'((?:[^'\\]|\\.)*)'", expression)
        assert text is not None, f"unexpected value: {expression}"
        return re.sub(r"\\(.)", r"\1", text[1])

    data = re.search(r"def fields = \[\n(.*?)\n\]", script, re.DOTALL)
    assert data is not None
    body = {}
    for line in data[1].split("\n"):
        entry = re.fullmatch(r"    \['(\w+)', (.+), ('.*')\],", line)
        assert entry is not None, f"unexpected field: {line}"
        assert entry[1] not in body, "duplicate form field"
        value = evaluate(entry[2])
        if value is None or not str(value).strip():
            value = evaluate(entry[3])
        body[entry[1]] = str(value)
    return body


def _plugin_call(
    root: ET.Element, variables: dict[str, Any] | None = None
) -> tuple[str | None, dict[str, str]]:
    """URL and form body of the service task that calls the plugin."""
    task = root.find(f".//{BPMN}serviceTask[@id='Task_ml_call_plugin']")
    assert task is not None
    inputs = {p.get("name"): p for p in task.iter(f"{CAMUNDA}inputParameter")}
    assert inputs["method"].text == "POST"
    headers = {e.get("key"): e.text for e in inputs["headers"].iter(f"{CAMUNDA}entry")}
    assert headers["Content-Type"] == "application/x-www-form-urlencoded"
    script = inputs["payload"].findtext(f"{CAMUNDA}script")
    assert script is not None
    return inputs["url"].text, _form_body(script, variables)


@pytest.mark.parametrize(
    ("model", "plugin", "body"),
    [
        pytest.param(
            K_MEANS,
            "classical-k-means@v0-1-2",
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
            "classical-k-medoids@v0-1-2",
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
            "optics@v0-1-2",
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
                "metricEnum": "minkowski",
                "minkowskiP": "3.0",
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
        pytest.param(
            SVM,
            "svm@v0-1-2",
            {
                **SVM_FILES,
                "kernelEnum": "pauli_kernel",
                "regularizationC": "0.5",
                "degree": "2",
                "dataMapsEnum": "suzuki_kernel8",
                "entanglementPattern": "linear",
                "paulis": "Z,XX",
                "reps": "1",
                "shots": "100",
                "backend": "aer_qasm_simulator",
                "ibmqToken": "",
                "customBackend": "",
                "visualize": "true",
                "resolution": "0",
            },
            id="svm",
        ),
        pytest.param(
            QUANTUM_NETWORK,
            "qnn@v0-1-2",
            {
                **DATA_FILES,
                "networkEnum": "dressed_quantum_net",
                "epochs": "3",
                "optimizer": "adamW",
                "lr": "0.01",
                "batchSize": "4",
                "weightInit": "zero",
                "randomlyShuffle": "False",
                "nQubits": "2",
                "qDepth": "1",
                "preprocessLayers": "4,3",
                "postprocessLayers": "3",
                "weightsToWiggle": "1",
                "diffMethod": "parameter_shift",
                "device": "aer_qasm_simulator",
                "shots": "100",
                "ibmqToken": "",
                "customBackend": "",
                "visualize": "true",
                "resolution": "0",
            },
            id="quantum-neural-network",
        ),
        pytest.param(
            NETWORK,
            "qnn@v0-1-2",
            {
                **DATA_FILES,
                **UNUSED_QUANTUM_FIELDS,
                "networkEnum": "feed_forward_net",
                "epochs": "3",
                "optimizer": "adamW",
                "lr": "0.01",
                "batchSize": "4",
                "weightInit": "zero",
                "randomlyShuffle": "False",
                "hiddenLayers": "16,8",
                "ibmqToken": "",
                "customBackend": "",
                "visualize": "true",
                "resolution": "0",
            },
            id="neural-network",
        ),
        pytest.param(
            NEAREST_NEIGHBOURS,
            "quantum-k-nearest-neighbours@v0-2-2",
            {
                **DATA_FILES,
                "k": "3",
                "variant": "basheer_hamming_qknn",
                "expItr": "5",
                "slack": "0.1",
                "minimizeQubitCount": "True",
                "backend": "aer_qasm_simulator",
                "shots": "100",
                "ibmqToken": "",
                "customBackend": "",
                "visualize": "true",
                "resolution": "0",
            },
            id="quantum-k-nearest-neighbours",
        ),
        pytest.param(
            PARZEN_WINDOWS,
            "quantum-parzen-window@v0-2-2",
            {
                **DATA_FILES,
                "windowSize": "2",
                "variant": "ruan_window",
                "minimizeQubitCount": "True",
                "backend": "aer_qasm_simulator",
                "shots": "100",
                "ibmqToken": "",
                "customBackend": "",
                "visualize": "true",
            },
            id="quantum-parzen-windows",
        ),
        pytest.param(
            KERNEL_ESTIMATOR,
            "qiskit-quantum-kernel-estimation@v0-2-2",
            {
                "entityPointsUrl1": POINTS_URL,
                "entityPointsUrl2": "",
                "kernel": "pauli_feature_map",
                "entanglementPattern": "linear",
                "nQbits": "3",
                "paulis": "Z,XX",
                "reps": "1",
                "shots": "100",
                "backend": "aer_qasm_simulator",
                "ibmqToken": "",
                "customBackend": "",
            },
            id="quantum-kernel-estimator",
        ),
        pytest.param(
            CLASSIFIER,
            "vqc@v0-1-2",
            {
                **CLASSIFIER_FILES,
                "featureMap": "pauli_feature_map",
                "entanglementPatternFeatureMap": "linear",
                "repsFeatureMap": "1",
                "paulis": "Z,XX",
                "vqcAnsatz": "efficient_su2",
                "entanglementPatternAnsatz": "circular",
                "repsAnsatz": "3",
                "optimizer": "spsa",
                "maxitr": "20",
                "shots": "100",
                "backend": "aer_qasm_simulator",
                "ibmqToken": "",
                "customBackend": "",
                "resolution": "0",
            },
            id="variational-quantum-classifier",
        ),
    ],
)
def test_plugin_call_with_all_options(
    model: dict[str, Any], plugin: str, body: dict[str, str]
) -> None:
    url, actual_body = _plugin_call(_workflow(**model))
    assert url == f"{PLUGINS_URL}/{plugin}/process/"
    assert actual_body == body


def test_autoencoder_call_with_all_options() -> None:
    url, body = _plugin_call(_workflow(**AUTOENCODER))
    assert url == f"{PLUGINS_URL}/hybrid-autoencoder@v0-2-2/process/pennylane/"
    assert body == {
        "trainPointsUrl": POINTS_URL,
        "testPointsUrl": f"{POINTS_URL}&test",
        "numberOfQubits": "4",
        "embeddingSize": "3",
        "qnnName": "qnn1",
        "trainingSteps": "10",
        "backend": "aer_qasm_simulator",
        "shots": "50",
        "ibmqToken": "",
        "customBackend": "",
    }


@pytest.mark.parametrize("test_points", [{}, {"testPointsUrl": " "}])
def test_defaults_of_autoencoder(test_points: dict[str, str]) -> None:
    """Without test points the training points are used, QHAna needs both."""
    inputs = {"trainingPointsUrl": POINTS_URL, **test_points}
    _, body = _plugin_call(_workflow({"pluginName": "Hybrid Autoencoder"}, inputs))
    assert body == {
        "trainPointsUrl": POINTS_URL,
        "testPointsUrl": POINTS_URL,
        "numberOfQubits": "3",
        "embeddingSize": "2",
        "qnnName": "qnn3",
        "trainingSteps": "100",
        "backend": "pennylane_default_qubit",
        "shots": "100",
        "ibmqToken": "",
        "customBackend": "",
    }


@pytest.mark.parametrize(
    ("variables", "expected"),
    [({"clusters": 7}, "7"), ({"clusters": ""}, "3"), ({}, "3")],
)
def test_placeholder_is_read_when_the_workflow_runs(
    variables: dict[str, Any], expected: str
) -> None:
    """An empty placeholder gets the default, like an unset input."""
    inputs = {"entityPointsUrl": POINTS_URL, "numberOfClusters": "clusters"}
    _, body = _plugin_call(_workflow(K_MEANS["node"], inputs), variables)
    assert body["numClusters"] == expected


def test_special_characters_in_url() -> None:
    """The URL can not break out of the text in the payload script."""
    url = POINTS_URL + "&c='${x}\"\\"
    _, body = _plugin_call(_workflow(K_MEANS["node"], {"entityPointsUrl": url}))
    assert body["entityPointsUrl"] == url


def test_failed_plugin_call_stops_the_workflow() -> None:
    """The error of QHAna is shown instead of polling a job that does not exist."""
    root = _workflow(**K_MEANS)
    task = root.find(f".//{BPMN}serviceTask[@id='Task_ml_call_plugin']")
    assert task is not None
    output = task.find(f".//{CAMUNDA}outputParameter[@name='deploymentId']")
    assert output is not None
    script = output.findtext(f"{CAMUNDA}script")
    assert script is not None
    check = re.search(r"if \(statusCode >= 400\) \{\n\s+throw .*\$\{response\}", script)
    assert check is not None
    assert check.start() < script.index("def redirectUrl")


def test_polling_waits_before_it_repeats() -> None:
    """QHAna is asked for the result right away and then again after a pause."""
    root = _workflow(**K_MEANS)
    flows = {
        (flow.get("sourceRef"), flow.get("targetRef")): flow
        for flow in root.iter(f"{BPMN}sequenceFlow")
    }
    steps = ["call_plugin", "gateway_3", "poll_job_res", "gateway_4", "poll_timer"]
    call, entry, poll, done, timer = (f"Task_ml_{step}" for step in steps)
    for flow in [(call, entry), (entry, poll), (poll, done), (done, timer)]:
        assert flow in flows
    assert (timer, entry) in flows
    assert (done, entry) not in flows

    condition = flows[done, timer].findtext(f"{BPMN}conditionExpression")
    assert condition is not None
    for state in ("FINISHED", "SUCCESS", "ERROR", "FAILURE"):
        assert f'statusJob != "{state}"' in condition

    event = root.find(f".//{BPMN}intermediateCatchEvent[@id='{timer}']")
    assert event is not None
    # the order is fixed by the BPMN schema
    tags = [child.tag.removeprefix(BPMN) for child in event]
    assert tags == ["incoming", "outgoing", "timerEventDefinition"]
    assert event.findtext(f".//{BPMN}timeDuration") == "PT5S"


def test_poll_timer_is_drawn_above_the_poll_task() -> None:
    root = _workflow(**K_MEANS)

    def bounds(element: str) -> tuple[int, ...]:
        shape = root.find(f".//{BPMNDI}BPMNShape[@bpmnElement='Task_ml_{element}']")
        assert shape is not None
        box = shape.find(f"{DC}Bounds")
        assert box is not None
        return tuple(int(box.attrib[key]) for key in ("x", "y", "width", "height"))

    x, y, width, height = bounds("poll_timer")
    task_x, task_y, task_width, _ = bounds("poll_job_res")
    assert (width, height) == (36, 36)
    assert x + width / 2 == task_x + task_width / 2
    assert 0 <= y < y + height < task_y


@pytest.mark.parametrize(
    ("model", "required", "body"),
    [
        pytest.param(
            K_MEANS,
            {},
            {"numClusters": "3", "maxiter": "200", "relativeResidual": "5"},
            id="k-means",
        ),
        pytest.param(
            K_MEDOIDS,
            {},
            {
                "numClusters": "3",
                "maxiter": "200",
                "initEnum": "random",
                "methodEnum": "pam",
            },
            id="k-medoids",
        ),
        pytest.param(
            OPTICS,
            # 0 is a value and not a missing input
            {"minSamples": 3, "minClusterSize": 0, "leafSize": 20, "minSteepness": 0.0},
            {
                "methodEnum": "xi",
                "minSamples": "3",
                "maxEpsilon": "-1",
                "epsilon": "-1",
                "xi": "0.0",
                "minClusterSize": "0",
                "algorithmEnum": "auto",
                "leafSize": "20",
                "metricEnum": "euclidean",
                "minkowskiP": "2",
            },
            id="optics",
        ),
        pytest.param(
            QUANTUM_K_MEANS,
            {},
            {
                "clustersCnt": "3",
                "variant": "negative_rotation",
                "tol": "0.0",
                "maxRuns": "200",
                "backend": "aer_statevector_simulator",
                "shots": "1024",
                "ibmqToken": "***",
                "customBackend": "",
            },
            id="quantum-k-means",
        ),
    ],
)
def test_defaults_of_unset_options(
    model: dict[str, Any], required: dict[str, Any], body: dict[str, str]
) -> None:
    node = {key: model["node"][key] for key in ("pluginName", "clusteringAlgorithm")}
    inputs = {"entityPointsUrl": POINTS_URL, **required}
    _, actual_body = _plugin_call(_workflow(node, inputs))
    assert actual_body == {
        "entityPointsUrl": POINTS_URL,
        **body,
        "visualize": "true",
    }


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        (
            "Support Vector Machine",
            {
                **SVM_FILES,
                "kernelEnum": "rbf",
                "regularizationC": "1.0",
                "degree": "3",
                "dataMapsEnum": "havlicek_kernel",
                "entanglementPattern": "full",
                "paulis": "Z,ZZ",
                "reps": "2",
                "shots": "1000",
                "backend": "aer_statevector_simulator",
                "resolution": "0",
            },
        ),
        (
            "Quantum Neural Network",
            {
                **DATA_FILES,
                "networkEnum": "dressed_quantum_net",
                "epochs": "2",
                "optimizer": "adam",
                "lr": "0.07",
                "batchSize": "10",
                "weightInit": "uniform",
                "randomlyShuffle": "true",
                "nQubits": "5",
                "qDepth": "5",
                "preprocessLayers": "",
                "postprocessLayers": "",
                "weightsToWiggle": "0",
                "diffMethod": "best",
                "device": "pennylane_default_qubit",
                "shots": "1000",
                "resolution": "0",
            },
        ),
        (
            "Neural Network",
            {
                **DATA_FILES,
                **UNUSED_QUANTUM_FIELDS,
                "networkEnum": "feed_forward_net",
                "epochs": "20",
                "optimizer": "adam",
                "lr": "0.07",
                "batchSize": "10",
                "weightInit": "standard_normal",
                "randomlyShuffle": "true",
                "hiddenLayers": "8",
                "resolution": "0",
            },
        ),
        (
            "Quantum K-Nearest Neighbours",
            {
                **DATA_FILES,
                "k": "1",
                "variant": "simple_fidelity_qknn",
                "expItr": "10",
                "slack": "0.05",
                "minimizeQubitCount": "false",
                "backend": "aer_statevector_simulator",
                "shots": "1024",
                "resolution": "0",
            },
        ),
        (
            "Quantum Parzen Windows",
            {
                **DATA_FILES,
                "windowSize": "1",
                "variant": "ruan_window",
                "minimizeQubitCount": "false",
                "backend": "pennylane_default",
                "shots": "1024",
            },
        ),
    ],
)
def test_defaults_of_unset_settings(name: str, expected: dict[str, str]) -> None:
    _, body = _plugin_call(_workflow({"pluginName": name}, SVM["inputs"]))
    assert body == {
        **expected,
        "ibmqToken": "",
        "customBackend": "",
        "visualize": "true",
    }


def test_defaults_of_kernel_estimator() -> None:
    node = {**KERNEL_ESTIMATOR["node"], "parameters": {"nQbits": 2}}
    _, body = _plugin_call(_workflow(node, KERNEL_ESTIMATOR["inputs"]))
    assert body == {
        "entityPointsUrl1": POINTS_URL,
        "entityPointsUrl2": "",
        "kernel": "zz_feature_map",
        "entanglementPattern": "full",
        "nQbits": "2",
        "paulis": "Z,ZZ",
        "reps": "2",
        "shots": "1024",
        "backend": "aer_statevector_simulator",
        "ibmqToken": "",
        "customBackend": "",
    }


def test_defaults_of_variational_classifier() -> None:
    node = {"pluginName": "Variational Quantum Classifier"}
    _, body = _plugin_call(_workflow(node, CLASSIFIER["inputs"]))
    assert body == {
        **CLASSIFIER_FILES,
        "featureMap": "zz_feature_map",
        "entanglementPatternFeatureMap": "full",
        "repsFeatureMap": "2",
        "paulis": "Z,ZZ",
        "vqcAnsatz": "real_amplitudes",
        "entanglementPatternAnsatz": "full",
        "repsAnsatz": "2",
        "optimizer": "cobyla",
        "maxitr": "100",
        "shots": "1024",
        "backend": "aer_statevector_simulator",
        "ibmqToken": "",
        "customBackend": "",
        "resolution": "0",
    }


@pytest.mark.parametrize("parameters", [{}, {"nQbits": " "}])
def test_missing_required_setting_is_named(parameters: dict[str, Any]) -> None:
    node = {**KERNEL_ESTIMATOR["node"], "parameters": parameters}
    with pytest.raises(ProcessingException) as error:
        _workflow(node, KERNEL_ESTIMATOR["inputs"])
    message = "The block 'Quantum Kernel Estimator' needs a value for: nQbits."
    assert error.value.msg == message


@pytest.mark.parametrize(
    ("model", "name"),
    [
        (QUANTUM_NETWORK, "epochs"),
        (NETWORK, "epochs"),
        (NEAREST_NEIGHBOURS, "k"),
        (PARZEN_WINDOWS, "windowSize"),
        (AUTOENCODER, "numberOfQubits"),
        (AUTOENCODER, "embeddingSize"),
        (AUTOENCODER, "trainingSteps"),
    ],
)
@pytest.mark.parametrize(("value", "expected"), [(7, "7"), ("placeholder", "9")])
def test_connected_input_wins_over_setting(
    model: dict[str, Any], name: str, value: int | str, expected: str
) -> None:
    inputs = {**model["inputs"], name: value}
    _, body = _plugin_call(_workflow(model["node"], inputs), {"placeholder": 9})
    assert body[name] == expected


def test_settings_are_text_and_not_a_placeholder() -> None:
    """A setting can neither read a process variable nor break the payload script."""
    parameters = {"kernelEnum": "x', 'y", "paulis": "Z"}
    node = {"pluginName": "Support Vector Machine", "parameters": parameters}
    _, body = _plugin_call(_workflow(node, SVM["inputs"]), {"Z": "variable"})
    assert body["kernelEnum"] == "x', 'y"
    assert body["paulis"] == "Z"


@pytest.mark.parametrize(
    ("model", "parameters", "message"),
    [
        (
            SVM,
            {"kernel": "rbf", "degree": 2, "trainPointsUrl": "x", "ibmqToken": "x"},
            "The block 'Support Vector Machine' has no setting named: "
            "kernel, trainPointsUrl, ibmqToken.",
        ),
        (
            NETWORK,
            {"nQubits": 2, "networkEnum": "dressed_quantum_net"},
            "The block 'Neural Network' has no setting named: nQubits, networkEnum.",
        ),
        (
            PARZEN_WINDOWS,
            {"variant": "ruan_window"},
            "The block 'Quantum Parzen Windows' has no setting named: variant.",
        ),
        (
            KERNEL_ESTIMATOR,
            {"nQbits": 2, "entityPointsUrl2": POINTS_URL},
            "The block 'Quantum Kernel Estimator' has no setting named: "
            "entityPointsUrl2.",
        ),
        (
            CLASSIFIER,
            {"repsAnsatz": 1, "reps": 1, "nQbits": 2},
            "The block 'Variational Quantum Classifier' has no setting named: "
            "reps, nQbits.",
        ),
        (
            AUTOENCODER,
            {"embeddingSize": 2, "visualize": True},
            "The block 'Hybrid Autoencoder' has no setting named: visualize.",
        ),
        (
            K_MEANS,
            {"numClusters": 3},
            "The block 'Classical Clustering' with the algorithm 'k-means' "
            "has no setting named: numClusters.",
        ),
    ],
)
def test_unknown_settings_are_named(
    model: dict[str, Any], parameters: dict[str, Any], message: str
) -> None:
    with pytest.raises(ProcessingException) as error:
        _workflow({**model["node"], "parameters": parameters}, model["inputs"])
    assert error.value.msg == message
    assert error.value.node is not None
    assert error.value.node.id == "ml"


@pytest.mark.parametrize("value", [None, [1], {"a": 1}])
def test_setting_must_be_a_single_value(value: Any) -> None:
    with pytest.raises(ValidationError, match="parameters"):
        _request({**SVM["node"], "parameters": {"degree": value}}, SVM["inputs"])


@pytest.mark.parametrize(
    ("value", "expected"), [(1, "1.0"), ("1.5", "1.5"), (None, "2")]
)
def test_minkowski_p(value: float | str | None, expected: str) -> None:
    node = {**OPTICS["node"], "minkowskiP": value}
    _, body = _plugin_call(_workflow(node, OPTICS["inputs"]))
    assert body["minkowskiP"] == expected


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("abc", "valid number"),
        (0.5, "greater than or equal to 1"),
        (0, "greater than or equal to 1"),
        (-2, "greater than or equal to 1"),
    ],
)
def test_invalid_minkowski_p_is_rejected(value: float | str, message: str) -> None:
    with pytest.raises(ValidationError, match=message) as error:
        _request({**OPTICS["node"], "minkowskiP": value}, OPTICS["inputs"])
    assert "minkowskiP" in error.value.errors()[0]["loc"]


@pytest.mark.parametrize(
    ("model", "missing"),
    [
        (K_MEANS, ["entityPointsUrl"]),
        (K_MEDOIDS, ["entityPointsUrl"]),
        (QUANTUM_K_MEANS, ["entityPointsUrl"]),
        (OPTICS, ["entityPointsUrl"]),
        (OPTICS, ["minSamples"]),
        (OPTICS, ["minClusterSize"]),
        (OPTICS, ["leafSize"]),
        (OPTICS, ["minSteepness"]),
        (OPTICS, ["entityPointsUrl", "minSamples", "leafSize"]),
        (SVM, ["trainingDataUrl"]),
        (SVM, ["trainingLabelsUrl", "testDataUrl", "testLabelsUrl"]),
        (QUANTUM_NETWORK, ["testLabelsUrl"]),
        (NETWORK, ["testDataUrl", "testLabelsUrl"]),
        (NEAREST_NEIGHBOURS, ["testLabelsUrl"]),
        (PARZEN_WINDOWS, ["testLabelsUrl"]),
        (KERNEL_ESTIMATOR, ["entityPointsUrl"]),
        (CLASSIFIER, ["trainingDataUrl", "trainingLabelsUrl"]),
        (CLASSIFIER, ["testDataUrl", "testLabelsUrl"]),
        (AUTOENCODER, ["trainingPointsUrl"]),
    ],
)
def test_missing_required_inputs_are_named(
    model: dict[str, Any], missing: list[str]
) -> None:
    node = model["node"]
    inputs = {k: v for k, v in model["inputs"].items() if k not in missing}
    with pytest.raises(ProcessingException) as error:
        _workflow(node, inputs)
    block = f"The block '{node['pluginName']}'"
    if "clusteringAlgorithm" in node:
        block += f" with the algorithm '{node['clusteringAlgorithm']}'"
    assert error.value.msg == f"{block} needs a value for: {', '.join(missing)}."
    assert error.value.node is not None
    assert error.value.node.id == "ml"


def test_empty_entity_points_url_is_missing() -> None:
    with pytest.raises(ProcessingException, match="needs a value for: entityPointsUrl"):
        _workflow(K_MEANS["node"], {"entityPointsUrl": " "})


@pytest.mark.parametrize(
    ("model", "variable", "plugin"),
    [
        (K_MEANS, "QHANA_CLASSICAL_K_MEANS_VERSION", "classical-k-means"),
        (K_MEDOIDS, "QHANA_CLASSICAL_K_MEDOIDS_VERSION", "classical-k-medoids"),
        (OPTICS, "QHANA_CLASSICAL_OPTICS_VERSION", "optics"),
        (QUANTUM_K_MEANS, "QHANA_QUANTUM_K_MEANS_VERSION", "quantum-k-means"),
        (SVM, "QHANA_SVM_VERSION", "svm"),
        (QUANTUM_NETWORK, "QHANA_QNN_VERSION", "qnn"),
        (NETWORK, "QHANA_QNN_VERSION", "qnn"),
        (
            NEAREST_NEIGHBOURS,
            "QHANA_QUANTUM_K_NEAREST_NEIGHBOURS_VERSION",
            "quantum-k-nearest-neighbours",
        ),
        (
            PARZEN_WINDOWS,
            "QHANA_QUANTUM_PARZEN_WINDOW_VERSION",
            "quantum-parzen-window",
        ),
        (
            KERNEL_ESTIMATOR,
            "QHANA_QUANTUM_KERNEL_ESTIMATION_VERSION",
            "qiskit-quantum-kernel-estimation",
        ),
        (CLASSIFIER, "QHANA_VQC_VERSION", "vqc"),
        (AUTOENCODER, "QHANA_HYBRID_AUTOENCODER_VERSION", "hybrid-autoencoder"),
    ],
)
def test_plugin_version_from_settings(
    model: dict[str, Any],
    variable: str,
    plugin: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(variable, "v9.8.7")
    get_settings.cache_clear()
    try:
        url, _ = _plugin_call(_workflow(**model))
    finally:
        get_settings.cache_clear()
    assert url is not None
    assert url.startswith(f"{PLUGINS_URL}/{plugin}@v9-8-7/process/")


@pytest.mark.parametrize(
    ("name", "algorithm", "message"),
    [
        (
            "Quantum Convolutional Neural Network",
            None,
            "The block 'Quantum Convolutional Neural Network' is not supported in workflows.",
        ),
        (
            "Quantum Convolutional Neural Network",
            "k-means",
            "The block 'Quantum Convolutional Neural Network' with the algorithm 'k-means' is not supported in workflows.",
        ),
        (
            "Quantum Clustering",
            "optics",
            "The block 'Quantum Clustering' with the algorithm 'optics' is not supported in workflows.",
        ),
        (
            "Classical Clustering",
            None,
            "The block 'Classical Clustering' is not supported in workflows.",
        ),
    ],
)
def test_unsupported_plugin_is_named(
    name: str, algorithm: str | None, message: str
) -> None:
    node = {"pluginName": name, "clusteringAlgorithm": algorithm}
    with pytest.raises(ProcessingException) as error:
        _workflow(node, {"entityPointsUrl": POINTS_URL})
    assert error.value.msg == message
    assert error.value.node is not None
    assert error.value.node.id == "ml"


def test_bpmn_generation_error_is_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unexpected errors are not swallowed either."""

    def build(_: BpmnBuilder) -> None:
        raise ValueError("broken builder")

    monkeypatch.setattr(BpmnBuilder, "build", build)
    with pytest.raises(ValueError, match="broken builder"):
        _workflow(**K_MEANS)


def test_client_gets_error_of_unsupported_plugin() -> None:
    request = _request({"pluginName": "Quantum Convolutional Neural Network"}, {})
    message = "The block 'Quantum Convolutional Neural Network' is not supported in workflows."

    with TestClient(app) as client:
        created = client.post("/compile", content=request.model_dump_json()).json()
        status = client.get(f"/status/{created['uuid']}").json()
        debug = client.post("/debug/compile", content=request.model_dump_json())

    assert status["status"] == "failed"
    assert debug.is_client_error
    for problem in (status["result"], debug.json()):
        assert problem["status"] == HTTPStatus.BAD_REQUEST
        assert problem["type"] == "ProcessingException"
        assert problem["detail"].strip() == message
        assert problem["node"]["id"] == "ml"
