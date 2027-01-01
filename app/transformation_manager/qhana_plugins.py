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


ENTITY_POINTS = PluginField("entityPointsUrl", input="entityPointsUrl", is_url=True)
VISUALIZE = PluginField("visualize", default="true")
NO_RESOLUTION = PluginField("resolution", default="0")
"""Skips the colored background of the plot, it classifies thousands of extra points."""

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
            PluginField("trainPointsUrl", input="trainingDataUrl", is_url=True),
            PluginField("trainLabelPointsUrl", input="trainingLabelsUrl", is_url=True),
            PluginField("testPointsUrl", input="testDataUrl", is_url=True),
            # optional in the form, but the plugin fails at the end without it
            PluginField("testLabelPointsUrl", input="testLabelsUrl", is_url=True),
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
}
"""The supported blocks: name of the block and selected algorithm -> plugin."""
