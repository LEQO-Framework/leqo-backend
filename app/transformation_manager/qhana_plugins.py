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
}
"""The supported blocks: name of the block and selected algorithm -> plugin."""
