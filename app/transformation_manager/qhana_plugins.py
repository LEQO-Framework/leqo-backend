"""
Describes how the machine learning blocks are mapped to the plugins of QHAna.

Each block of the frontend becomes a call to one plugin. A plugin is started with a form,
its fields are listed here with the names that QHAna expects.
"""

from collections.abc import Callable
from dataclasses import dataclass

from app.config import Settings


@dataclass(frozen=True)
class PluginField:
    """One field of the form that starts a QHAna plugin."""

    name: str
    """Name of the form field in QHAna."""

    input: str | None = None
    """Input of the block that sets the value."""

    fallback_input: str | None = None
    """Input of the block that is used if the other input has no value."""

    option: str | None = None
    """Attribute of the plugin node that sets the value."""

    setting: bool = False
    """The value can be set in the parameters of the plugin node, an input takes precedence."""

    default: str | None = None
    """Used if no value is set, a field without a default is required."""

    is_url: bool = False
    """Text that is not a number is an URL and not the name of a process variable."""


@dataclass(frozen=True)
class QhanaPlugin:
    """A QHAna plugin and the form that starts it."""

    label: str
    """Name that is shown in the workflow."""

    name: str
    """Name of the plugin in QHAna."""

    version: Callable[[Settings], str]
    """Reads the version of the plugin from the settings."""

    fields: tuple[PluginField, ...]

    path: str = "/process/"
    """Path of the plugin that receives the form."""


ENTITY_POINTS = PluginField("entityPointsUrl", input="entityPointsUrl", is_url=True)
VISUALIZE = PluginField("visualize", default="true")
NO_RESOLUTION = PluginField("resolution", default="0")
"""Skips the colored background of the plot, it classifies thousands of extra points."""

TRAINING_AND_TEST_DATA = (
    PluginField("trainPointsUrl", input="trainingDataUrl", is_url=True),
    PluginField("trainLabelPointsUrl", input="trainingLabelsUrl", is_url=True),
    PluginField("testPointsUrl", input="testDataUrl", is_url=True),
    # optional in the form, but the plugins fail at the end without it
    PluginField("testLabelPointsUrl", input="testLabelsUrl", is_url=True),
)
NETWORK_TRAINING = (
    PluginField("optimizer", setting=True, default="adam"),
    PluginField("lr", setting=True, default="0.07"),
    PluginField("batchSize", setting=True, default="10"),
    PluginField("randomlyShuffle", setting=True, default="true"),
)

QHANA_PLUGINS: dict[tuple[str, str | None], QhanaPlugin] = {
    ("Classical Clustering", "k-means"): QhanaPlugin(
        label="Classical K-Means",
        name="classical-k-means",
        version=lambda settings: settings.qhana_classical_k_means_version,
        fields=(
            ENTITY_POINTS,
            PluginField("numClusters", input="numberOfClusters", default="3"),
            PluginField("maxiter", input="maxIterations", default="200"),
            PluginField("relativeResidual", input="relativeResidual", default="5"),
            VISUALIZE,
        ),
    ),
    ("Classical Clustering", "k-medoids"): QhanaPlugin(
        label="Classical K-Medoids",
        name="classical-k-medoids",
        version=lambda settings: settings.qhana_classical_k_medoids_version,
        fields=(
            ENTITY_POINTS,
            PluginField("numClusters", input="numberOfClusters", default="3"),
            PluginField("maxiter", input="maxIterations", default="200"),
            PluginField("initEnum", option="initEnum", default="random"),
            PluginField("methodEnum", option="algorithmEnum", default="pam"),
            VISUALIZE,
        ),
    ),
    ("Classical Clustering", "optics"): QhanaPlugin(
        label="Classical OPTICS",
        name="optics",
        version=lambda settings: settings.qhana_classical_optics_version,
        fields=(
            ENTITY_POINTS,
            PluginField("methodEnum", option="methodEnum", default="xi"),
            PluginField("minSamples", input="minSamples"),
            PluginField("maxEpsilon", input="maxDistance", default="-1"),
            PluginField("epsilon", input="epsilon", default="-1"),
            PluginField("xi", input="minSteepness"),
            PluginField("minClusterSize", input="minClusterSize"),
            PluginField("algorithmEnum", option="algorithmEnum", default="auto"),
            PluginField("leafSize", input="leafSize"),
            PluginField("metricEnum", option="metricEnum", default="euclidean"),
            PluginField("minkowskiP", option="minkowskiP", default="2"),
            VISUALIZE,
        ),
    ),
    ("Quantum Clustering", "k-means"): QhanaPlugin(
        label="Quantum K-Means",
        name="quantum-k-means",
        version=lambda settings: settings.qhana_quantum_k_means_version,
        fields=(
            ENTITY_POINTS,
            PluginField("clustersCnt", input="numberOfClusters", default="3"),
            PluginField("variant", option="variant", default="negative_rotation"),
            PluginField("tol", input="tolerance", default="0.0"),
            PluginField("maxRuns", input="maxIterations", default="200"),
            PluginField("backend", default="aer_statevector_simulator"),
            PluginField("shots", default="1024"),
            PluginField("ibmqToken", default="***"),
            PluginField("customBackend", default=""),
            VISUALIZE,
        ),
    ),
    ("Support Vector Machine", None): QhanaPlugin(
        label="Support Vector Machine",
        name="svm",
        version=lambda settings: settings.qhana_svm_version,
        fields=(
            *TRAINING_AND_TEST_DATA,
            PluginField("trainKernelUrl", default=""),
            PluginField("testKernelUrl", default=""),
            PluginField("kernelEnum", setting=True, default="rbf"),
            PluginField("regularizationC", setting=True, default="1.0"),
            PluginField("degree", setting=True, default="3"),
            PluginField("dataMapsEnum", setting=True, default="havlicek_kernel"),
            PluginField("entanglementPattern", setting=True, default="full"),
            PluginField("paulis", setting=True, default="Z,ZZ"),
            PluginField("reps", setting=True, default="2"),
            PluginField("shots", setting=True, default="1000"),
            PluginField("backend", setting=True, default="aer_statevector_simulator"),
            PluginField("ibmqToken", default=""),
            PluginField("customBackend", default=""),
            VISUALIZE,
            NO_RESOLUTION,
        ),
    ),
    ("Quantum Neural Network", None): QhanaPlugin(
        label="Quantum Neural Network",
        name="qnn",
        version=lambda settings: settings.qhana_qnn_version,
        fields=(
            *TRAINING_AND_TEST_DATA,
            PluginField("networkEnum", default="dressed_quantum_net"),
            PluginField("epochs", input="epochs", setting=True, default="2"),
            PluginField("weightInit", setting=True, default="uniform"),
            *NETWORK_TRAINING,
            PluginField("nQubits", setting=True, default="5"),
            PluginField("qDepth", setting=True, default="5"),
            PluginField("preprocessLayers", setting=True, default=""),
            PluginField("postprocessLayers", setting=True, default=""),
            PluginField("weightsToWiggle", setting=True, default="0"),
            PluginField("diffMethod", setting=True, default="best"),
            PluginField("device", setting=True, default="pennylane_default_qubit"),
            PluginField("shots", setting=True, default="1000"),
            PluginField("ibmqToken", default=""),
            PluginField("customBackend", default=""),
            VISUALIZE,
            NO_RESOLUTION,
        ),
    ),
    ("Neural Network", None): QhanaPlugin(
        label="Neural Network",
        name="qnn",
        version=lambda settings: settings.qhana_qnn_version,
        fields=(
            *TRAINING_AND_TEST_DATA,
            PluginField("networkEnum", default="feed_forward_net"),
            PluginField("epochs", input="epochs", setting=True, default="20"),
            PluginField("weightInit", setting=True, default="standard_normal"),
            *NETWORK_TRAINING,
            PluginField("hiddenLayers", setting=True, default="8"),
            # required by the form, but only used by the quantum network
            PluginField("nQubits", default="1"),
            PluginField("qDepth", default="1"),
            PluginField("weightsToWiggle", default="0"),
            PluginField("diffMethod", default="best"),
            PluginField("device", default="pennylane_default_qubit"),
            PluginField("shots", default="1"),
            PluginField("ibmqToken", default=""),
            PluginField("customBackend", default=""),
            VISUALIZE,
            NO_RESOLUTION,
        ),
    ),
    ("Quantum K-Nearest Neighbours", None): QhanaPlugin(
        label="Quantum K-Nearest Neighbours",
        name="quantum-k-nearest-neighbours",
        version=lambda settings: settings.qhana_quantum_k_nearest_neighbours_version,
        fields=(
            *TRAINING_AND_TEST_DATA,
            PluginField("k", input="k", setting=True, default="1"),
            # the variants with the hamming distance only accept binary data
            PluginField("variant", setting=True, default="simple_fidelity_qknn"),
            PluginField("expItr", setting=True, default="10"),
            PluginField("slack", setting=True, default="0.05"),
            PluginField("minimizeQubitCount", setting=True, default="false"),
            PluginField("backend", setting=True, default="aer_statevector_simulator"),
            PluginField("shots", setting=True, default="1024"),
            PluginField("ibmqToken", default=""),
            PluginField("customBackend", default=""),
            VISUALIZE,
            NO_RESOLUTION,
        ),
    ),
    ("Quantum Parzen Windows", None): QhanaPlugin(
        label="Quantum Parzen Windows",
        name="quantum-parzen-window",
        version=lambda settings: settings.qhana_quantum_parzen_window_version,
        fields=(
            *TRAINING_AND_TEST_DATA,
            PluginField("windowSize", input="windowSize", setting=True, default="1"),
            PluginField("variant", default="ruan_window"),
            PluginField("minimizeQubitCount", setting=True, default="false"),
            # aer returns wrong labels with QHAna v0.2.2 instead of an error
            PluginField("backend", setting=True, default="pennylane_default"),
            PluginField("shots", setting=True, default="1024"),
            PluginField("ibmqToken", default=""),
            PluginField("customBackend", default=""),
            VISUALIZE,
        ),
    ),
    ("Quantum Kernel Estimator", None): QhanaPlugin(
        label="Quantum Kernel Estimator",
        name="qiskit-quantum-kernel-estimation",
        version=lambda settings: settings.qhana_quantum_kernel_estimation_version,
        fields=(
            PluginField("entityPointsUrl1", input="entityPointsUrl", is_url=True),
            # empty compares the points with each other
            PluginField("entityPointsUrl2", default=""),
            PluginField("kernel", setting=True, default="zz_feature_map"),
            PluginField("entanglementPattern", setting=True, default="full"),
            # must be the number of columns of the data, so there is no default
            PluginField("nQbits", setting=True),
            PluginField("paulis", setting=True, default="Z,ZZ"),
            PluginField("reps", setting=True, default="2"),
            PluginField("shots", setting=True, default="1024"),
            PluginField("backend", setting=True, default="aer_statevector_simulator"),
            PluginField("ibmqToken", default=""),
            PluginField("customBackend", default=""),
        ),
    ),
    ("Variational Quantum Classifier", None): QhanaPlugin(
        label="Variational Quantum Classifier",
        name="vqc",
        version=lambda settings: settings.qhana_vqc_version,
        fields=(
            PluginField("trainDataUrl", input="trainingDataUrl", is_url=True),
            PluginField("trainLabelsUrl", input="trainingLabelsUrl", is_url=True),
            PluginField("testDataUrl", input="testDataUrl", is_url=True),
            # optional in the form, but the plugin fails at the end without it
            PluginField("testLabelsUrl", input="testLabelsUrl", is_url=True),
            PluginField("featureMap", setting=True, default="zz_feature_map"),
            PluginField("entanglementPatternFeatureMap", setting=True, default="full"),
            PluginField("repsFeatureMap", setting=True, default="2"),
            PluginField("paulis", setting=True, default="Z,ZZ"),
            PluginField("vqcAnsatz", setting=True, default="real_amplitudes"),
            PluginField("entanglementPatternAnsatz", setting=True, default="full"),
            PluginField("repsAnsatz", setting=True, default="2"),
            PluginField("optimizer", setting=True, default="cobyla"),
            PluginField("maxitr", setting=True, default="100"),
            PluginField("shots", setting=True, default="1024"),
            PluginField("backend", setting=True, default="aer_statevector_simulator"),
            PluginField("ibmqToken", default=""),
            PluginField("customBackend", default=""),
            NO_RESOLUTION,
        ),
    ),
    ("Hybrid Autoencoder", None): QhanaPlugin(
        label="Hybrid Autoencoder",
        name="hybrid-autoencoder",
        version=lambda settings: settings.qhana_hybrid_autoencoder_version,
        path="/process/pennylane/",
        fields=(
            PluginField("trainPointsUrl", input="trainingPointsUrl", is_url=True),
            # optional in the form, but the plugin fails without it
            PluginField(
                "testPointsUrl",
                input="testPointsUrl",
                fallback_input="trainingPointsUrl",
                default="",
                is_url=True,
            ),
            PluginField(
                "numberOfQubits", input="numberOfQubits", setting=True, default="3"
            ),
            PluginField(
                "embeddingSize", input="embeddingSize", setting=True, default="2"
            ),
            PluginField("qnnName", setting=True, default="qnn3"),
            PluginField(
                "trainingSteps", input="trainingSteps", setting=True, default="100"
            ),
            PluginField("backend", setting=True, default="pennylane_default_qubit"),
            PluginField("shots", setting=True, default="100"),
            PluginField("ibmqToken", default=""),
            PluginField("customBackend", default=""),
        ),
    ),
}
"""The supported blocks: name of the block and selected algorithm -> plugin."""
