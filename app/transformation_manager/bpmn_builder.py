from __future__ import annotations
import uuid
import xml.etree.ElementTree as ET
from collections import defaultdict, deque
from typing import Any, Tuple, Optional
from app.transformation_manager import bpmn_templates as GroovyScript
from app.model.CompileRequest import CompileRequest
from app.transformation_manager.api_connector import (
    add_http_connector,
    api_connector_task_id,
    is_api_connector,
)
from app.transformation_manager.python_service import (
    PythonServiceInterface,
    is_python_implementation,
    parse_python_implementation,
    python_service_deployment_model_url,
    python_service_task_id,
    python_service_topic,
)
from app.transformation_manager.qaoa_optimization import (
    MAX_EVALUATIONS,
    find_qaoa_node,
    is_dimacs_problem,
    loop_condition,
    max_iterations_variable,
    model_for_group,
    optimizer_node,
    set_parameters_script,
    variable_prefix,
)
from app.transformation_manager.workflow_loop import (
    condition_variables,
    is_workflow_loop,
    loop_body_order,
    loop_condition_expression,
    loop_counter_variable,
    loop_gateway_id,
)
import json

# BPMN namespaces
BPMN2_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
BPMNDI_NS = "http://www.omg.org/spec/BPMN/20100524/DI"
DC_NS = "http://www.omg.org/spec/DD/20100524/DC"
DI_NS = "http://www.omg.org/spec/DD/20100524/DI"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
CAMUNDA_NS = "http://camunda.org/schema/1.0/bpmn"
QUANTME_NS = "https://github.com/UST-QuAntiL/QuantME-Quantum4BPMN"
OpenTOSCA_NS = "https://github.com/UST-QuAntiL/OpenTOSCA"
ZEEBE_NS = "http://camunda.org/schema/zeebe/1.0"

# Layout Configuration
BPMN_START_X = 252
BPMN_START_Y = 222
BPMN_TASK_WIDTH = 120
BPMN_TASK_HEIGHT = 80
BPMN_GAP_X = 100
BPMN_GAP_Y = 150
BPMN_CHAIN_X_OFFSET = 170
BPMN_CHAIN_Y_BASE = 200
BPMN_EVENT_WIDTH = 36
BPMN_EVENT_HEIGHT = 36
BPMN_GW_WIDTH = 50
BPMN_GW_HEIGHT = 50
BPMN_FLOW_ID_LENGTH = 7
BPMN_AGENT_HEIGHT = 170
BPMN_AGENT_WIDTH_BASE = 100
BPMN_AGENT_WIDHT_GAP = 50

LITERAL_TYPES = {"int", "float", "bool", "bit", "string"}
"""Types of the data type nodes that are written into process variables."""


def literal_task_id(node_id: str) -> str:
    """ID of the service task that writes the value of a data type node."""
    return f"Task_{node_id}"


class BpmnBuilder:
    def __init__(
        self,
        process_id: str,
        nodes: dict[str, Any],
        edges: list[tuple[str, str]],
        metadata: dict[str, Any] | None = None,
        start_event_classical_nodes: list[Any] | None = None,
        original_request: CompileRequest | None = None,
        qasm: str | None = None,
    ):
        """
        Initializes the BpmnBuilder.

        Args:
            process_id: Unique identifier for the process.
            nodes: Dictionary of program nodes.
            edges: List of edges (source, target).
            metadata: Process metadata.
            start_event_classical_nodes: List of classical nodes to be inputs on Start Event.
            containsPlaceholder: Whether to generate the placeholder workflow structure.
            original_request: Original compile request of the model.
            qasm: The finished qasm string, if it already exists.
        """
        self.original_request = original_request.model_dump()
        self.model_json = json.dumps(self.original_request)

        self.process_id = process_id
        self.nodes = nodes
        self.edges = edges
        self.metadata = metadata or {}
        self.start_event_classical_nodes = start_event_classical_nodes or []
        self.containsPlaceholder = False
        self.containsPlugin = False
        self.qasm_str = qasm
        self.placeholder_values = []

        self.chain_level = 0
        # (level, number of tasks) of the row the last service chain was put into, so
        # that consecutive service tasks are laid out in one row instead of one each
        self._service_row: tuple[int, int] | None = None
        self.chain_heads = []
        self.chain_ends = []

        self.is_agentic_flow = False

        self._register_namespaces()
        self._init_xml()

        self.start_id = "StartEvent_1"
        self.end_id = "EndEvent_1"
        self.final_user_task_id = "Task_analyze_results"
        self.service_task_ids = set()  # python and api connector tasks
        self.task_positions = {}
        self.inserted_chains = {}
        self.human_tasks = {}
        self.fail_job_tasks = {}
        self.fail_transf_tasks = {}
        self.update_tasks = {}
        self.alt_ends = defaultdict(list)
        self.alt_end_event_ids = set()

        self.task_positions_per_node = {}
        self.flow_map_per_node = {}
        self.diagram_info_per_node = {}
        self.python_interfaces: dict[str, PythonServiceInterface] = {}

        # nodes incl. the bodies of loops (repeat nodes become loops of service tasks)
        self.all_nodes = dict(self.nodes)
        for node in self.nodes.values():
            if is_workflow_loop(node):
                self.all_nodes.update({n.id: n for n in node.block.nodes})
        self.loops: dict[str, tuple[str, str, str]] = {}  # gateway, first, last task
        # quantum groups with a QAOA node are optimized in a loop (camunda 7 only):
        # group id -> (qaoa node, generated optimizer node)
        self.qaoa_groups = {} if self.is_agentic_flow else self._collect_qaoa_groups()
        for _, optimizer in self.qaoa_groups.values():
            self.all_nodes[optimizer.id] = optimizer
        self.qaoa_loop_backs: set[tuple[str, str]] = set()  # for the diagram
        # data type nodes: node id -> (task id, variable name, value), camunda 7 only
        self.literal_variables = (
            {} if self.is_agentic_flow else self._collect_literal_variables()
        )

        self.sub_processes = {}  # for agentic nodes
        self.flow_map_per_subprocess = {}  # for agentic nodes
        self.task_positions_per_node_per_subprocess = {}

    def _register_namespaces(self) -> None:
        """Registers XML namespaces used in BPMN generation."""
        ET.register_namespace("bpmn", BPMN2_NS)
        ET.register_namespace("bpmndi", BPMNDI_NS)
        ET.register_namespace("dc", DC_NS)
        ET.register_namespace("di", DI_NS)
        ET.register_namespace("camunda", CAMUNDA_NS)
        ET.register_namespace("xsi", XSI_NS)
        ET.register_namespace("zeebe", ZEEBE_NS)
        ET.register_namespace("opentosca", OpenTOSCA_NS)

    def _init_xml(self) -> None:
        """Initializes the base XML structure (definitions and process)."""
        self.placeholder_values = self.extract_placeholder_values()
        # containsPlaceholder flag is determined in the backend
        if self.placeholder_values:
            self.containsPlaceholder = True
        print("containsPlaceholder: ", self.containsPlaceholder)

        self.editableOperatorNodes = (
            self.extract_editable_operators_with_multiple_mappings()
        )
        if self.editableOperatorNodes:
            self.is_agentic_flow = True

        if self.containsPlaceholder:
            suffix = "contains_placeholder"
        else:
            suffix = "no_placeholder"

        self.defs = ET.Element(
            self.qn(BPMN2_NS, "definitions"),
            {
                "id": f"Definitions_{uuid.uuid4().hex[:8]}",
                "targetNamespace": "http://bpmn.io/schema/bpmn",
                "exporter": "QuantME Modeler",
                "exporterVersion": "4.5.0-nightly.20220628",
            },
        )

        # Base process attributes
        process_attrs = {
            "id": f"Process_{self.process_id}_{suffix}",
            "isExecutable": "true",
        }

        # Only add historyTimeToLive for camunda 7
        if not self.is_agentic_flow:
            process_attrs[self.qn(CAMUNDA_NS, "historyTimeToLive")] = "360000"

        self.process = ET.SubElement(
            self.defs, self.qn(BPMN2_NS, "process"), process_attrs
        )

    def qn(self, ns: str, tag: str) -> str:
        """Returns the qualified name string {namespace}tag."""
        return f"{{{ns}}}{tag}"

    def new_flow(self) -> str:
        """Generates a unique ID for a sequence flow."""
        return f"Flow_{uuid.uuid4().hex[:BPMN_FLOW_ID_LENGTH]}"

    def _add_form_definition(self, element: ET.Element, form_id: str):
        """Helper to attach a Camunda 8 form to a BPMN element."""
        ext = ET.SubElement(element, self.qn(BPMN2_NS, "extensionElements"))
        ET.SubElement(ext, self.qn(ZEEBE_NS, "formDefinition"), {"formId": form_id})

    def build(self) -> tuple[str, list[str]]:
        """
        Builds the complete BPMN XML and returns it along with the list of created tasks.

        Returns:
            A tuple containing the XML string and a list of all activity IDs.
        """
        self._create_start_event()
        self._create_end_event()

        # data type nodes are written into process variables first
        if self.literal_variables:
            self._create_literal_chain()

        # Create Chains (connected afterwards in topological order)
        for start_node in self._topological_order():
            node = self.nodes[start_node]
            if is_python_implementation(node):
                print("creating python service flow")
                self._create_python_flow(start_node)
                continue
            if is_api_connector(node):
                print("creating api connector flow")
                self._create_api_connector_flow(start_node)
                continue
            if is_workflow_loop(node):
                print("creating loop flow")
                self._create_loop_flow(start_node)
                continue
            if start_node in self.qaoa_groups:
                print("creating qaoa optimization flow")
                self._create_qaoa_flow(start_node)
                continue

            self.containsPlugin = getattr(node, "type", None) == "plugin"

            if self.containsPlugin:
                print("creating plugin flow")
                self._create_plugin_flow(start_node)
            elif self.containsPlaceholder:
                print("creating placeholder flow")
                self._create_placeholder_flow(start_node)
            elif self.is_agentic_flow:
                print("creating agentic flow")
                self._create_agentic_flow(start_node)
            else:
                print("creating nonPlaceholder flow")
                self._create_non_placeholder_flow(start_node)

        # Connect chains if there are multiple
        self.connect_chains()
        self._finish_loops()

        if self.is_agentic_flow:
            # Message
            msg = ET.SubElement(
                self.defs,
                self.qn(BPMN2_NS, "message"),
                {"id": f"Message_1", "name": "ai-agent-message"},
            )
            ext_msg = ET.SubElement(msg, self.qn(BPMN2_NS, "extensionElements"))
            ET.SubElement(
                ext_msg,
                self.qn(ZEEBE_NS, "subscription"),
                {"correlationKey": "=ai-agent-message"},
            )

        self._create_diagram()

        if len(self.sub_processes.keys()) > 0:
            self._create_subprocess_diagrams()

        all_activities = list(self.nodes.keys())
        for start_node, chain in self.inserted_chains.items():
            all_activities.extend(chain)
            for task_map in [
                self.human_tasks,
                self.fail_job_tasks,
                self.update_tasks,
                self.fail_transf_tasks,
            ]:
                task_id = task_map.get(start_node)
                if task_id:
                    all_activities.append(task_id)
            if self.alt_ends.get(start_node):
                if len(self.alt_ends[start_node]) >= 1:
                    all_activities.append(self.alt_ends[start_node][0])
                if len(self.alt_ends[start_node]) >= 2:
                    all_activities.append(self.alt_ends[start_node][-1])
        if self.final_user_task_id in self.task_positions_per_node:
            all_activities.append(self.final_user_task_id)
        all_activities = [x for x in all_activities if x is not None]

        self.remove_invalid_incoming_outgoing(self.process)

        self.indent(self.defs)
        return ET.tostring(self.defs, encoding="unicode"), all_activities

    def get_multi_mapping_nodes(self, target_group: str):
        """Get all nodes of the quantum group of the given start node that 1) is editable and 2) has more than one mapping."""
        group_nodes = []

        # Iterate through the all nodes in the original request
        nodes = self.original_request.get("nodes", [])
        for node in nodes:
            if node.get("isDataType", True) == False:
                node_id = node.get("id")

                # node belongs to target quantum group
                node_meta = self.metadata.get(node_id, {})
                belongs_to_group = node_meta.get("quantum_group") == target_group

                # node is editableNode
                is_editable = node.get("type") == "editableNode"

                # node has more than 1 mapping
                mappings = node.get("mapping", [])
                # has_multiple_mappings = isinstance(mappings, list) and len(mappings) > 1
                has_at_least_one_mapping = (
                    isinstance(mappings, list) and len(mappings) > 0
                )

                if belongs_to_group and is_editable and has_at_least_one_mapping:
                    group_nodes.append(node)

        return group_nodes

    def indent(self, elem, level=0):
        """
        Adds indentations to the ElementTree-XML-Object for a pretty print.
        """
        i = "\n" + level * "  "
        if len(elem):
            if not elem.text or not elem.text.strip():
                elem.text = i + "  "
            for child in elem:
                self.indent(child, level + 1)
                if not child.tail or not child.tail.strip():
                    child.tail = i + "  "
            if not elem.tail or not elem.tail.strip():
                elem.tail = i
        else:
            if level and (not elem.tail or not elem.tail.strip()):
                elem.tail = i

    def remove_invalid_incoming_outgoing(self, process):
        for el in process.findall(".//*[@id]"):
            tag = el.tag
            # just extract the last part
            if tag.endswith("startEvent"):
                for c in list(el):
                    if c.tag.endswith("incoming"):
                        el.remove(c)
            if tag.endswith("endEvent"):
                for c in list(el):
                    if c.tag.endswith("outgoing"):
                        el.remove(c)

    def _fix_incoming_outgoing_order(self, element):
        """Sort extension, then all incoming, then all outgoing, then the rest."""
        # sort all children
        ext = [c for c in list(element) if c.tag.endswith("extensionElements")]
        incomings = [c for c in list(element) if c.tag.endswith("incoming")]
        outgoings = [c for c in list(element) if c.tag.endswith("outgoing")]
        rest = [c for c in list(element) if c not in ext + incomings + outgoings]
        for c in list(element):
            element.remove(c)
        for c in ext + incomings + outgoings + rest:
            element.append(c)

    def _create_plugin_flow(
        self,
        start_node: str,
    ) -> None:
        """Creates a flow for plugins."""

        # generate the plugin chain
        self._create_chain_clustering(start_node)

        # Layout
        positions = self._calculate_plugin_layout(start_node)
        self.task_positions_per_node[start_node] = positions

        # Connect Flows
        flow_map = self._connect_plugin_flows(start_node)
        self.flow_map_per_node[start_node] = flow_map

        # Important: Set the variable back to False to enable mixed workflows
        self.containsPlugin = False

        self.chain_level += 1

    def _create_agentic_flow(self, start_node: str) -> None:
        """
        Creates agentic flow for editable nodes with multiple mappings.
        """
        print("agentic for", start_node)
        # generate chain
        self._create_chain_agentic(start_node)

        # Layout
        positions = self._calculate_agentic_layout(start_node)
        self.task_positions_per_node[start_node] = positions

        # connect Flows
        flow_map = self._connect_agentic_flows(start_node)
        self.flow_map_per_node[start_node] = flow_map

        self.chain_level += 1

    def _create_python_task(self, node_id: str) -> str:
        """
        Creates an external service task for a python implementation.
        The task is executed by the generated service of the service deployment models.

        :return: ID of the created task.
        """
        node = self.all_nodes[node_id]
        task_id = python_service_task_id(node_id)
        topic = python_service_topic(node_id)
        attrs = {"id": task_id, "name": getattr(node, "label", None) or node_id}

        if self.is_agentic_flow:  # camunda 8
            task = ET.SubElement(self.process, self.qn(BPMN2_NS, "serviceTask"), attrs)
            ext = ET.SubElement(task, self.qn(BPMN2_NS, "extensionElements"))
            ET.SubElement(ext, self.qn(ZEEBE_NS, "taskDefinition"), {"type": topic})
        else:  # camunda 7
            attrs[self.qn(CAMUNDA_NS, "type")] = "external"
            attrs[self.qn(CAMUNDA_NS, "topic")] = topic
            attrs[self.qn(CAMUNDA_NS, "asyncAfter")] = "true"
            # the service is deployed from this model and bound to the topic by the frontend
            attrs[self.qn(OpenTOSCA_NS, "deploymentModelUrl")] = (
                python_service_deployment_model_url(node_id)
            )
            task = ET.SubElement(self.process, self.qn(BPMN2_NS, "serviceTask"), attrs)
            self._add_python_inputs(node_id, task)

        self.service_task_ids.add(task_id)
        return task_id

    def _create_api_connector_task(self, node_id: str) -> str:
        """
        Creates a service task with a Camunda http-connector for an API connector node.
        The request is sent by the engine, the outputs are written as process variables.

        :return: ID of the created task.
        """
        node = self.all_nodes[node_id]
        task_id = api_connector_task_id(node_id)
        task = ET.SubElement(
            self.process,
            self.qn(BPMN2_NS, "serviceTask"),
            {
                "id": task_id,
                "name": getattr(node, "label", None) or node_id,
                self.qn(CAMUNDA_NS, "asyncAfter"): "true",
                self.qn(CAMUNDA_NS, "exclusive"): "false",
            },
        )
        ext = ET.SubElement(task, self.qn(BPMN2_NS, "extensionElements"))
        add_http_connector(ext, node, CAMUNDA_NS)

        self.service_task_ids.add(task_id)
        return task_id

    def _create_service_chain(self, start_node: str, task_id: str) -> None:
        """Registers a single service task as its own chain."""
        self.inserted_chains[start_node] = (task_id,)
        self.chain_heads.append(task_id)
        self.chain_ends.append(task_id)

        # Layout: consecutive service tasks share a row, left to right
        row = self._service_row
        continues_row = row is not None and row[0] == self.chain_level - 1
        level, index = (row[0], row[1]) if continues_row else (self.chain_level, 0)
        x = BPMN_START_X + BPMN_CHAIN_X_OFFSET + index * (BPMN_TASK_WIDTH + BPMN_GAP_X)
        y = BPMN_CHAIN_Y_BASE + level * (BPMN_TASK_HEIGHT + BPMN_GAP_Y)
        self.task_positions_per_node[start_node] = {task_id: (x, y)}

        # Connect Flows
        flow_map = []
        if self.chain_level == 0:
            flow_map.append((self.new_flow(), self.start_id, task_id))
        for fid, src, tgt in flow_map:
            self._create_sequence_flow(fid, src, tgt)
        self.flow_map_per_node[start_node] = flow_map

        self._service_row = (level, index + 1)
        if not continues_row:
            self.chain_level += 1

    def _create_python_flow(self, start_node: str) -> None:
        """Creates the chain of a python implementation."""
        self._create_service_chain(start_node, self._create_python_task(start_node))

    def _create_api_connector_flow(self, start_node: str) -> None:
        """Creates the chain of an API connector node."""
        self._create_service_chain(
            start_node, self._create_api_connector_task(start_node)
        )

    def _create_loop_flow(self, start_node: str) -> None:
        """
        Creates a loop for a repeat node with a condition or service nodes:
        an exclusive gateway checks the condition and either runs the tasks of the
        loop body, which lead back to the gateway, or leaves the loop (default flow).
        """
        node = self.nodes[start_node]
        gateway_id = loop_gateway_id(start_node)
        self._create_exclusive_gateway(gateway_id, node.condition or "repeat")

        task_ids = []
        for body_node in loop_body_order(node):
            if is_python_implementation(body_node):
                task_ids.append(self._create_python_task(body_node.id))
            elif is_api_connector(body_node):
                task_ids.append(self._create_api_connector_task(body_node.id))
            else:
                msg = (
                    f"Node '{body_node.id}' of type '{getattr(body_node, 'type', None)}' "
                    "is not supported inside a loop of the workflow, only python "
                    "implementations and API connectors are."
                )
                raise ValueError(msg)
        if not task_ids:
            msg = f"The repeat node '{start_node}' does not contain any nodes."
            raise ValueError(msg)

        # condition variables that are not set in the workflow are asked at the start
        if self.start_form is not None:
            provided = self._provided_variables()
            for name in condition_variables(node):
                if name not in provided:
                    self._add_start_form_field(name)

        self.loops[start_node] = (gateway_id, task_ids[0], task_ids[-1])
        self.inserted_chains[start_node] = (gateway_id, *task_ids)
        self.chain_heads.append(gateway_id)
        self.chain_ends.append(gateway_id)

        # Layout: the gateway, the body in the row below it
        x = BPMN_START_X + BPMN_CHAIN_X_OFFSET
        y = BPMN_CHAIN_Y_BASE + self.chain_level * (BPMN_TASK_HEIGHT + BPMN_GAP_Y)
        positions = {
            gateway_id: (
                x + BPMN_TASK_WIDTH // 2 - BPMN_GW_WIDTH // 2,
                y + BPMN_TASK_HEIGHT // 2 - BPMN_GW_HEIGHT // 2,
            )
        }
        for i, task_id in enumerate(task_ids):
            positions[task_id] = (
                x + (i + 1) * (BPMN_TASK_WIDTH + BPMN_GAP_X),
                y + BPMN_TASK_HEIGHT + BPMN_GAP_Y // 2,
            )
        self.task_positions_per_node[start_node] = positions

        # Connect Flows: gateway -> body -> back to the gateway
        flow_map = []
        if self.chain_level == 0:
            flow_map.append((self.new_flow(), self.start_id, gateway_id))
        body = [gateway_id, *task_ids, gateway_id]
        flow_map.extend((self.new_flow(), src, tgt) for src, tgt in zip(body, body[1:]))
        for fid, src, tgt in flow_map:
            self._create_sequence_flow(fid, src, tgt)
        self.flow_map_per_node[start_node] = flow_map

        self.chain_level += 2  # the body occupies the row below the gateway

    def _collect_qaoa_groups(self) -> dict[str, tuple[Any, Any]]:
        """
        Finds the quantum groups with a QAOA node and creates their optimizer nodes.

        :return: group id -> (qaoa node, generated python node of the optimizer)
        """
        request_nodes = self.original_request.get("nodes", [])
        groups = {}
        for group_id in self.nodes:
            member_ids = {
                node_id
                for node_id, data in self.metadata.items()
                if isinstance(data, dict) and data.get("quantum_group") == group_id
            }
            if not member_ids:
                continue
            qaoa = find_qaoa_node(
                [node for node in request_nodes if node.get("id") in member_ids]
            )
            if qaoa is not None:
                groups[group_id] = (qaoa, optimizer_node(group_id, qaoa))
        return groups

    def _create_qaoa_flow(self, start_node: str) -> None:
        """
        Creates the optimization loop of a quantum group with a QAOA node: the placeholder
        chain (compile, execute) with the current parameters, followed by the optimizer,
        which leads back to the start of the chain until the optimization converged.
        See :mod:`app.transformation_manager.qaoa_optimization`.
        """
        qaoa, optimizer = self.qaoa_groups[start_node]
        member_ids = {
            node_id
            for node_id, data in self.metadata.items()
            if isinstance(data, dict) and data.get("quantum_group") == start_node
        }
        model = model_for_group(self.original_request, member_ids, qaoa)

        self._create_chain_placeholder(
            start_node,
            set_vars_script=set_parameters_script(model, qaoa),
            set_vars_name="Set QAOA Parameters",
        )
        optimizer_task_id = self._create_python_task(optimizer.id)
        gateway_id = f"Task_{start_node}_gateway_optimize"
        self._create_exclusive_gateway(
            gateway_id, "Converged or max iterations reached?"
        )

        # workflow input: maximum number of iterations of the loop
        if self.start_form is not None:
            ET.SubElement(
                self.start_form,
                self.qn(CAMUNDA_NS, "formField"),
                {
                    "id": max_iterations_variable(qaoa.id),
                    "label": "Max Iterations (QAOA)",
                    "type": "string",
                    "defaultValue": str(MAX_EVALUATIONS),
                },
            )

        setvars1_id = self.inserted_chains[start_node][0]
        human_id = self.human_tasks[start_node]

        # Layout: optimizer and gateway between "Set Variables" and "Analyze Results"
        positions = self._calculate_placeholder_layout(start_node)
        human_x, y = positions[human_id]
        positions[optimizer_task_id] = (human_x, y)
        positions[human_id] = (human_x + 2 * (BPMN_TASK_WIDTH + BPMN_GAP_X), y)
        self._place_gateway_between(optimizer_task_id, human_id, gateway_id, positions)
        self.task_positions_per_node[start_node] = positions

        # Connect Flows
        flow_map = self._connect_placeholder_flows(
            start_node, results_target=optimizer_task_id
        )
        optimize_flows = [
            (self.new_flow(), optimizer_task_id, gateway_id),
            (self.new_flow(), gateway_id, setvars1_id),
            (self.new_flow(), gateway_id, human_id),
        ]
        for fid, src, tgt in optimize_flows:
            self._create_sequence_flow(fid, src, tgt)
        flow_map.extend(optimize_flows)
        self.flow_map_per_node[start_node] = flow_map

        # neither converged nor max iterations reached: back to the start of the loop
        # with the new parameters, otherwise (default flow) analyze the results
        gateway = self.process.find(f".//*[@id='{gateway_id}']")
        gateway.set("default", optimize_flows[2][0])
        loop_back = self.process.find(f".//*[@id='{optimize_flows[1][0]}']")
        cond = ET.SubElement(
            loop_back,
            self.qn(BPMN2_NS, "conditionExpression"),
            {self.qn(XSI_NS, "type"): "bpmn:tFormalExpression"},
        )
        cond.text = loop_condition(qaoa.id)
        loop_back.set("name", "no")
        self.process.find(f".//*[@id='{optimize_flows[2][0]}']").set("name", "yes")
        self.qaoa_loop_backs.add((gateway_id, setvars1_id))

        # "Analyze Results" shows the solution (e.g. maximum cut and partition)
        human = self.process.find(f".//*[@id='{human_id}']")
        form = ET.SubElement(
            ET.SubElement(human, self.qn(BPMN2_NS, "extensionElements")),
            self.qn(CAMUNDA_NS, "formData"),
        )
        prefix = variable_prefix(qaoa.id)
        bitstring_label, value_label, partition_label = {
            "MaxCut": (
                "Maximum cut bitstring (character i = node i)",
                "Cut value (cut edges)",
                "Partition (nodes with 0 / nodes with 1)",
            ),
            "Max2SAT": (
                "Assignment (character i = qubit i, 1 = true)",
                "Satisfied clauses",
                "Variables (false / true)",
            ),
            "GraphColoring": (
                "Coloring (character i = node i)",
                "Conflicts (edges with the same color)",
                "Color classes (color 0 / color 1)",
            ),
        }[qaoa.problem]
        if qaoa.problem == "Max2SAT" and is_dimacs_problem(qaoa):
            bitstring_label = "Assignment (character i = variable i+1, 1 = true)"
            partition_label = "Variables (false / true)"
        for name, label in [
            ("optimizer", "Optimizer"),
            ("solution_bitstring", bitstring_label),
            ("solution_value", value_label),
            ("partition", partition_label),
            ("best_cost", "Best expected cost"),
            ("gamma", "Gamma"),
            ("beta", "Beta"),
            ("iteration", "Iterations"),
            ("converged", "Converged"),
            ("max_iterations_reached", "Max iterations reached"),
        ]:
            field = ET.SubElement(
                form,
                self.qn(CAMUNDA_NS, "formField"),
                {"id": prefix + name, "label": label, "type": "string"},
            )
            validation = ET.SubElement(field, self.qn(CAMUNDA_NS, "validation"))
            ET.SubElement(
                validation, self.qn(CAMUNDA_NS, "constraint"), {"name": "readonly"}
            )

        self.chain_level += 1

    def _finish_loops(self) -> None:
        """
        Completes the loops after all chains are connected:

        * the flow into the body gets the loop condition,
        * the flow leaving the loop becomes the default flow of the gateway,
        * for a fixed number of iterations, the flows entering the loop reset the
          iteration counter and the flow back to the gateway increments it.

        Literals connected to the repeat node are set by the literal tasks at the start.
        """
        for node_id, (gateway_id, first_task, last_task) in self.loops.items():
            node = self.nodes[node_id]
            gateway = self.process.find(f".//*[@id='{gateway_id}']")
            counter = loop_counter_variable(node_id)
            assignments = {counter: "0"} if node.condition is None else {}

            for flow in self.process.findall(self.qn(BPMN2_NS, "sequenceFlow")):
                source, target = flow.get("sourceRef"), flow.get("targetRef")
                if source == gateway_id and target == first_task:
                    cond = ET.SubElement(
                        flow,
                        self.qn(BPMN2_NS, "conditionExpression"),
                        {self.qn(XSI_NS, "type"): "bpmn:tFormalExpression"},
                    )
                    cond.text = loop_condition_expression(node)
                elif source == gateway_id:
                    gateway.set("default", flow.get("id"))
                elif target == gateway_id and source == last_task:
                    if node.condition is None:
                        self._add_take_listener(flow, {counter: f"{counter} + 1"})
                elif target == gateway_id and assignments:
                    self._add_take_listener(flow, assignments)

    def _add_take_listener(self, flow: ET.Element, assignments: dict[str, str]) -> None:
        """
        Sets process variables when the sequence flow is taken.

        :param assignments: Variable name -> JUEL expression (without ``${}``).
        """
        ext = ET.Element(self.qn(BPMN2_NS, "extensionElements"))
        for name, expression in assignments.items():
            ET.SubElement(
                ext,
                self.qn(CAMUNDA_NS, "executionListener"),
                {
                    "event": "take",
                    "expression": f"${{execution.setVariable('{name}', {expression})}}",
                },
            )
        # extension elements must be the first child of the flow
        flow.insert(0, ext)

    @staticmethod
    def _expression_literal(value: Any) -> str:
        """Converts a literal value into a JUEL literal."""
        if value is None:
            return "null"
        if isinstance(value, bool):
            return json.dumps(value)
        if isinstance(value, int | float):
            return str(value)
        return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"

    def _collect_literal_variables(self) -> dict[str, tuple[str, str, Any]]:
        """
        Returns the data type nodes that are written into process variables, as
        node id -> (task id, variable name, value).

        The variable is named by the identifier of the outgoing edges (the output identifier
        of the data type node), or ``<task id>_variable`` if it has no identifier.
        """
        identifiers: dict[str, str] = {}
        for edge in self.original_request.get("edges", []):
            if edge.get("identifier"):
                identifiers.setdefault(edge["source"][0], edge["identifier"])

        variables = {}
        for node in self.original_request.get("nodes", []):
            if node.get("type") not in LITERAL_TYPES:
                continue
            node_id = node["id"]
            task_id = literal_task_id(node_id)
            variable = identifiers.get(node_id) or f"{task_id}_variable"
            variables[node_id] = (task_id, variable, node.get("value"))
        return variables

    def _create_literal_chain(self) -> None:
        """
        Creates a service task per data type node that writes its value into a process
        variable. These tasks form the first chain, directly after the start event.
        """
        task_ids = []
        for task_id, variable, value in self.literal_variables.values():
            expression = self._expression_literal(value)
            ET.SubElement(
                self.process,
                self.qn(BPMN2_NS, "serviceTask"),
                {
                    "id": task_id,
                    "name": f"{variable} = {value}",
                    self.qn(CAMUNDA_NS, "expression"): (
                        f"${{execution.setVariable('{variable}', {expression})}}"
                    ),
                },
            )
            self.service_task_ids.add(task_id)
            task_ids.append(task_id)

        key = "literal_variables"
        self.inserted_chains[key] = tuple(task_ids)
        self.chain_heads.append(task_ids[0])
        self.chain_ends.append(task_ids[-1])

        # Layout: one row, left to right
        x = BPMN_START_X + BPMN_CHAIN_X_OFFSET
        y = BPMN_CHAIN_Y_BASE + self.chain_level * (BPMN_TASK_HEIGHT + BPMN_GAP_Y)
        self.task_positions_per_node[key] = {
            task_id: (x + i * (BPMN_TASK_WIDTH + BPMN_GAP_X), y)
            for i, task_id in enumerate(task_ids)
        }

        # Connect Flows
        chain = [self.start_id, *task_ids] if self.chain_level == 0 else task_ids
        flow_map = [(self.new_flow(), src, tgt) for src, tgt in zip(chain, chain[1:])]
        for fid, src, tgt in flow_map:
            self._create_sequence_flow(fid, src, tgt)
        self.flow_map_per_node[key] = flow_map

        self.chain_level += 1

    def _python_interface(self, node_id: str) -> PythonServiceInterface:
        """Returns the (cached) parsed interface of a python node."""
        if node_id not in self.python_interfaces:
            self.python_interfaces[node_id] = parse_python_implementation(
                self.all_nodes[node_id].implementation
            ).interface
        return self.python_interfaces[node_id]

    def _provided_variables(self, node_id: str | None = None) -> set[str]:
        """
        Returns the variables set in the workflow, i.e. the variables of the data type
        nodes and the outputs of the python nodes (except the given one).
        """
        provided = {variable for _, variable, _ in self.literal_variables.values()}
        provided.update(
            output
            for other_id, other in self.all_nodes.items()
            if other_id != node_id and is_python_implementation(other)
            for output in self._python_interface(other_id).outputs
        )
        return provided

    def _add_start_form_field(self, name: str) -> None:
        """Adds an empty string field to the start form, if not already present."""
        if any(field.get("id") == name for field in self.start_form):
            return
        ET.SubElement(
            self.start_form,
            self.qn(CAMUNDA_NS, "formField"),
            {
                "id": name,
                "label": name,
                "type": "string",
                "defaultValue": "",
            },
        )

    def _python_literal_inputs(
        self, node_id: str, interface: PythonServiceInterface
    ) -> dict[str, str]:
        """
        Returns the inputs of a python node that are connected to a data type node,
        as input name -> process variable written by the data type node.

        An edge is matched to the @input variable with the same name as its variable
        (the identifier of the data type node). Other edges fall back to the input index
        (= position of the @input variable), if that input is not already provided by name.
        """
        literal_edges = [
            (edge, self.literal_variables[edge["source"][0]][1])
            for edge in self.original_request.get("edges", [])
            if edge["target"][0] == node_id
            and edge["source"][0] in self.literal_variables
        ]

        inputs: dict[str, str] = {}
        unmatched = []
        for edge, variable in literal_edges:
            if variable in interface.inputs:
                inputs[variable] = variable
            else:
                unmatched.append((edge, variable))
        for edge, variable in unmatched:
            input_index = edge["target"][1]
            if input_index < len(interface.inputs):
                inputs.setdefault(interface.inputs[input_index], variable)
        return inputs

    def _add_python_inputs(self, node_id: str, task: ET.Element) -> None:
        """
        Provides the inputs of a python node.

        Inputs connected to a data type node whose variable has another name are mapped
        with input parameters of the service task. Start form fields are only added for
        the remaining required inputs that are not set in the workflow, i.e. the values
        missing in the model.
        """
        interface = self._python_interface(node_id)
        provided = self._provided_variables(node_id)
        literal_inputs = self._python_literal_inputs(node_id, interface)

        mapped = {
            name: variable
            for name, variable in literal_inputs.items()
            if name != variable
        }
        if mapped:
            ext = ET.SubElement(task, self.qn(BPMN2_NS, "extensionElements"))
            input_output = ET.SubElement(ext, self.qn(CAMUNDA_NS, "inputOutput"))
            for name in interface.inputs:
                if name in mapped:
                    param = ET.SubElement(
                        input_output,
                        self.qn(CAMUNDA_NS, "inputParameter"),
                        {"name": name},
                    )
                    param.text = f"${{execution.getVariable('{mapped[name]}')}}"

        for name in interface.required_inputs:
            if name not in literal_inputs and name not in provided:
                self._add_start_form_field(name)

    def _topological_order(self) -> list[str]:
        """Returns all nodes in topological order (Kahn), ties keep insertion order."""
        incoming, outgoing = self._analyze_graph()
        in_degree = {nid: len(incoming[nid]) for nid in self.nodes}
        queue = deque(nid for nid in self.nodes if in_degree[nid] == 0)
        order = []
        while queue:
            nid = queue.popleft()
            order.append(nid)
            for succ in outgoing[nid]:
                if succ not in in_degree:
                    continue
                in_degree[succ] -= 1
                if in_degree[succ] == 0:
                    queue.append(succ)
        # cycles should not exist, but never drop nodes
        order.extend(nid for nid in self.nodes if nid not in order)
        return order

    def _create_placeholder_flow(
        self,
        start_node: str,
    ) -> None:
        """
        Creates a flow for flows with placeholder. Momentarily the containsPlaceholder
        variable is globally for the whole diagram instead of per start_node.
        """

        # Generate the placeholder chain
        self._create_chain_placeholder(start_node)

        # Layout
        positions = self._calculate_placeholder_layout(start_node)
        self.task_positions_per_node[start_node] = positions

        # Connect Flows
        flow_map = self._connect_placeholder_flows(start_node)
        self.flow_map_per_node[start_node] = flow_map

        self.chain_level += 1

    def _create_non_placeholder_flow(
        self,
        start_node: str,
    ) -> None:
        """
        Creates a flow for flows without a placeholder. Momentarily the containsPlaceholder
        variable is globally for the whole diagram instead of per start_node.
        """

        # Generate the nonPlaceholder chain
        self._create_chain_standard(start_node)

        # Layout
        positions = self._calculate_standard_layout(start_node)
        self.task_positions_per_node[start_node] = positions

        # Connect Flows
        flow_map = self._connect_standard_flows(start_node)
        self.flow_map_per_node[start_node] = flow_map

        self.chain_level += 1

    def _calculate_agentic_layout(self, node_id: str):
        """Calculates positions for all elements in the agentic flow."""
        x = BPMN_START_X + BPMN_CHAIN_X_OFFSET
        y = BPMN_CHAIN_Y_BASE + self.chain_level * (BPMN_TASK_HEIGHT + BPMN_GAP_Y)

        positions = {}
        # number_of_agentic_sub_flows = sum(s.endswith("_AI_Agent") for s in self.inserted_chains[node_id])
        # for i in range(number_of_agentic_sub_flows):
        # entry_gw, agent, feedback, sat_gw = self.inserted_chains[node_id]
        i = 0
        agentic_node_has_happened = False
        base_eid = ""
        for task in self.inserted_chains[node_id]:
            if "_gateway_" in task:
                y = (
                    BPMN_CHAIN_Y_BASE
                    + self.chain_level * (BPMN_TASK_HEIGHT + BPMN_GAP_Y)
                    + (BPMN_TASK_HEIGHT - BPMN_GW_HEIGHT) // 2
                )
            else:
                y = BPMN_CHAIN_Y_BASE + self.chain_level * (
                    BPMN_TASK_HEIGHT + BPMN_GAP_Y
                )
            if "AI_Agent" in task:
                base_eid = task.rsplit("_AI_Agent", 1)[0]
                positions[task] = (
                    x + i * (BPMN_TASK_WIDTH + BPMN_GAP_X),
                    y - (BPMN_AGENT_HEIGHT - BPMN_TASK_HEIGHT) / 2,
                )
                agentic_node_has_happened = True
            elif agentic_node_has_happened:
                corresponding_sub_process_keys = [
                    k for k in self.sub_processes if k.startswith(base_eid)
                ]  # filter correct sub-processes of this AI Agent Task
                number_of_sub_processes = len(corresponding_sub_process_keys)
                AGENT_WIDTH = (
                    BPMN_AGENT_WIDTH_BASE
                    + BPMN_AGENT_WIDHT_GAP * (number_of_sub_processes - 1)
                    + BPMN_TASK_WIDTH * number_of_sub_processes
                )
                positions[task] = (
                    x
                    + (i - 1) * (BPMN_TASK_WIDTH + BPMN_GAP_X)
                    + AGENT_WIDTH
                    + BPMN_GAP_X,
                    y,
                )
            else:
                positions[task] = (x + i * (BPMN_TASK_WIDTH + BPMN_GAP_X), y)
            i += 1
        return positions

    def _calculate_subprocess_layout(self, node_id: str):
        """Calculates positions for all elements in the agentic flow."""
        x = BPMN_START_X + BPMN_CHAIN_X_OFFSET
        y = BPMN_CHAIN_Y_BASE + (BPMN_TASK_HEIGHT + BPMN_GAP_Y)

        positions = {}
        # number_of_agentic_sub_flows = sum(s.endswith("_AI_Agent") for s in self.inserted_chains[node_id])
        # for i in range(number_of_agentic_sub_flows):
        # entry_gw, agent, feedback, sat_gw = self.inserted_chains[node_id]
        i = 0
        for task in self.sub_processes[node_id]:
            # if "AI_Agent" in last_task:
            #     base_eid = eid.rsplit("_AI_Agent", 1)[0]
            # corresponding_sub_process_keys = [k for k in self.sub_processes if k.startswith(base_eid)] # filter correct sub-processes of this AI Agent Task
            # number_of_sub_processes = len(corresponding_sub_process_keys)
            #     positions[task] = (x + (i-1) * (BPMN_TASK_WIDTH + BPMN_GAP_X) + width, y)
            if "Start" in task or "End" in task:
                positions[task] = (
                    x + i * (BPMN_TASK_WIDTH + BPMN_GAP_X),
                    y + (BPMN_TASK_HEIGHT - BPMN_EVENT_HEIGHT) / 2,
                )
            else:
                positions[task] = (
                    x + i * (BPMN_TASK_WIDTH + BPMN_GAP_X),
                    y,
                )  # evtl. dynamisch, damit es passt (wie groß könnten agentic Knoten werden?)
            i += 1
        return positions

    def _calculate_plugin_layout(
        self,
        start_node,
    ):
        """Calculates positions for all elements in the plugin flow."""
        positions = {}
        chain = self.inserted_chains[start_node]
        human_id = self.human_tasks[start_node]
        analyzefailedjob_id = self.fail_job_tasks[start_node]

        (
            call_plugin_id,
            gateway3_id,
            poll_job_id,
            gateway4_id,
            setvars2_id,
        ) = chain

        # Place first chain tasks at level 0; if multiple start nodes, they'll be stacked vertically
        x = BPMN_START_X + BPMN_CHAIN_X_OFFSET
        y = BPMN_CHAIN_Y_BASE + self.chain_level * (BPMN_TASK_HEIGHT + BPMN_GAP_Y)

        # Place tasks
        positions[call_plugin_id] = (x, y)
        positions[poll_job_id] = (x + (BPMN_TASK_WIDTH + BPMN_GAP_X), y)
        positions[setvars2_id] = (x + 2 * (BPMN_TASK_WIDTH + BPMN_GAP_X), y)
        positions[human_id] = (x + 3 * (BPMN_TASK_WIDTH + BPMN_GAP_X), y)
        positions[analyzefailedjob_id] = (
            x + 2 * (BPMN_TASK_WIDTH + BPMN_GAP_X),
            y + BPMN_TASK_HEIGHT + 30,
        )

        # Gateway 3
        self._place_gateway_between(call_plugin_id, poll_job_id, gateway3_id, positions)

        # Gateway 4
        self._place_gateway_between(poll_job_id, setvars2_id, gateway4_id, positions)

        if hasattr(self, "task_positions") and gateway3_id in self.task_positions:
            positions[gateway3_id] = self.task_positions[gateway3_id]
        if hasattr(self, "task_positions") and gateway4_id in self.task_positions:
            positions[gateway4_id] = self.task_positions[gateway4_id]

        # Alternative End-Events
        afj_x, afj_y = positions[analyzefailedjob_id]
        for altend_id in self.alt_ends.get(start_node, []):
            if altend_id.endswith("_alt_end_2"):
                positions[altend_id] = (
                    afj_x + BPMN_TASK_WIDTH + BPMN_GAP_X // 2,
                    afj_y + 22,
                )
            else:
                positions[altend_id] = (
                    x + 3 * (BPMN_TASK_WIDTH + BPMN_GAP_X) + 30,
                    afj_y + 22,
                )

        print("plugin layout calculated")

        return positions

    def _calculate_placeholder_layout(self, start_node: str):
        """Calculates positions for all elements in the placeholder flow."""
        positions = {}
        chain = self.inserted_chains[start_node]
        human_id = self.human_tasks[start_node]
        analyzefailedjob_id = self.fail_job_tasks[start_node]
        analyzefailedtransf_id = self.fail_transf_tasks[start_node]
        updatevars_id = self.update_tasks[start_node]

        (
            setvars1_id,
            backendreq_id,
            gateway1_id,
            pollstat_id,
            gateway2_id,
            retrievecirc_id,
            createdeploym_id,
            exejob_id,
            gateway3_id,
            getjobres_id,
            gateway4_id,
            setvars2_id,
        ) = chain

        # Place first chain tasks at level 0; if multiple start nodes, they'll be stacked vertically
        x = BPMN_START_X + BPMN_CHAIN_X_OFFSET
        y = BPMN_CHAIN_Y_BASE + self.chain_level * (BPMN_TASK_HEIGHT + BPMN_GAP_Y)

        # Place tasks
        positions[setvars1_id] = (x, y)
        positions[backendreq_id] = (x + (BPMN_TASK_WIDTH + BPMN_GAP_X), y)
        positions[pollstat_id] = (x + 2 * (BPMN_TASK_WIDTH + BPMN_GAP_X), y)
        positions[retrievecirc_id] = (x + 3 * (BPMN_TASK_WIDTH + BPMN_GAP_X), y)
        positions[createdeploym_id] = (x + 4 * (BPMN_TASK_WIDTH + BPMN_GAP_X), y)
        positions[exejob_id] = (x + 5 * (BPMN_TASK_WIDTH + BPMN_GAP_X), y)
        positions[getjobres_id] = (x + 6 * (BPMN_TASK_WIDTH + BPMN_GAP_X), y)
        positions[setvars2_id] = (x + 7 * (BPMN_TASK_WIDTH + BPMN_GAP_X), y)
        positions[human_id] = (x + 8 * (BPMN_TASK_WIDTH + BPMN_GAP_X), y)
        positions[updatevars_id] = (
            x + 2 * (BPMN_TASK_WIDTH + BPMN_GAP_X),
            y - BPMN_TASK_HEIGHT - 30,
        )
        positions[analyzefailedjob_id] = (
            x + 7 * (BPMN_TASK_WIDTH + BPMN_GAP_X),
            y + BPMN_TASK_HEIGHT + 30,
        )

        # Gateway 1
        self._place_gateway_between(backendreq_id, pollstat_id, gateway1_id, positions)

        # Gateway 2
        self._place_gateway_between(
            pollstat_id, retrievecirc_id, gateway2_id, positions
        )

        # Gateway 3
        self._place_gateway_between(exejob_id, getjobres_id, gateway3_id, positions)

        # Gateway 4
        self._place_gateway_between(getjobres_id, setvars2_id, gateway4_id, positions)

        gx2, _ = positions[retrievecirc_id]
        positions[analyzefailedtransf_id] = (
            gx2,
            y + BPMN_TASK_HEIGHT + 30,
        )

        if hasattr(self, "task_positions") and gateway1_id in self.task_positions:
            positions[gateway1_id] = self.task_positions[gateway1_id]
        if hasattr(self, "task_positions") and gateway2_id in self.task_positions:
            positions[gateway2_id] = self.task_positions[gateway2_id]
        if hasattr(self, "task_positions") and gateway3_id in self.task_positions:
            positions[gateway3_id] = self.task_positions[gateway3_id]
        if hasattr(self, "task_positions") and gateway4_id in self.task_positions:
            positions[gateway4_id] = self.task_positions[gateway4_id]

        # Alternative End-Events
        afj_x, afj_y = positions[analyzefailedjob_id]
        for altend_id in self.alt_ends.get(start_node, []):
            if altend_id.endswith("_alt_end_2"):
                positions[altend_id] = (
                    afj_x + BPMN_TASK_WIDTH + BPMN_GAP_X // 2,
                    afj_y + 22,
                )
            else:
                positions[altend_id] = (
                    x + 4 * (BPMN_TASK_WIDTH + BPMN_GAP_X),
                    afj_y + 22,
                )

        print("placeholder layout calculated")

        return positions

    def _calculate_standard_layout(self, start_node: str):
        """Calculates positions for all elements in the standard flow."""
        positions = {}
        chain = self.inserted_chains[start_node]
        human_id = self.human_tasks[start_node]
        analyzefailedjob_id = self.fail_job_tasks[start_node]

        (
            setcirc_id,
            createdeploym_id,
            exejob_id,
            gateway3_id,
            getjobres_id,
            gateway4_id,
            setvars2_id,
        ) = chain

        # Place first chain tasks at level 0; if multiple start nodes, they'll be stacked vertically
        x = BPMN_START_X + BPMN_CHAIN_X_OFFSET
        y = BPMN_CHAIN_Y_BASE + self.chain_level * (BPMN_TASK_HEIGHT + BPMN_GAP_Y)

        # Place tasks
        positions[setcirc_id] = (x, y)
        positions[createdeploym_id] = (x + (BPMN_TASK_WIDTH + BPMN_GAP_X), y)
        positions[exejob_id] = (x + 2 * (BPMN_TASK_WIDTH + BPMN_GAP_X), y)
        positions[getjobres_id] = (x + 3 * (BPMN_TASK_WIDTH + BPMN_GAP_X), y)
        positions[setvars2_id] = (x + 4 * (BPMN_TASK_WIDTH + BPMN_GAP_X), y)
        positions[human_id] = (x + 5 * (BPMN_TASK_WIDTH + BPMN_GAP_X), y)
        positions[analyzefailedjob_id] = (
            x + 4 * (BPMN_TASK_WIDTH + BPMN_GAP_X),
            y + BPMN_TASK_HEIGHT + 30,
        )

        # Gateway 3
        self._place_gateway_between(exejob_id, getjobres_id, gateway3_id, positions)

        # Gateway 4
        self._place_gateway_between(getjobres_id, setvars2_id, gateway4_id, positions)

        if hasattr(self, "task_positions") and gateway3_id in self.task_positions:
            positions[gateway3_id] = self.task_positions[gateway3_id]
        if hasattr(self, "task_positions") and gateway4_id in self.task_positions:
            positions[gateway4_id] = self.task_positions[gateway4_id]

        # Alternative End-Events
        afj_x, afj_y = positions[analyzefailedjob_id]
        for altend_id in self.alt_ends.get(start_node, []):
            if altend_id.endswith("_alt_end_2"):
                positions[altend_id] = (
                    afj_x + BPMN_TASK_WIDTH + BPMN_GAP_X // 2,
                    afj_y + 22,
                )
            else:
                positions[altend_id] = (
                    x + 3 * (BPMN_TASK_WIDTH + BPMN_GAP_X) + 30,
                    afj_y + 22,
                )

        print("standard layout calculated")

        return positions

    def _connect_plugin_flows(self, start_node):
        """Creates a sequence flow for plugin chains. Connecting the chains will be separately."""
        chain = self.inserted_chains[start_node]
        human_id = self.human_tasks[start_node]
        altend2_id = self.alt_ends[start_node][-1]
        analyzefailedjob_id = self.fail_job_tasks[start_node]

        (
            call_plugin_id,
            gateway3_id,
            poll_job_id,
            gateway4_id,
            setvars2_id,
        ) = chain

        self.chain_heads.append(chain[0])
        self.chain_ends.append(self.human_tasks[start_node])

        flow_map = []

        if self.chain_level == 0:
            flow_map.append((self.new_flow(), self.start_id, call_plugin_id))

        flow_map.append((self.new_flow(), call_plugin_id, gateway3_id))
        flow_map.append((self.new_flow(), gateway3_id, poll_job_id))
        flow_map.append((self.new_flow(), poll_job_id, gateway4_id))
        flow_map.append((self.new_flow(), gateway4_id, setvars2_id))
        flow_map.append((self.new_flow(), setvars2_id, human_id))
        flow_map.append((self.new_flow(), gateway4_id, analyzefailedjob_id))
        flow_map.append((self.new_flow(), analyzefailedjob_id, altend2_id))
        flow_map.append((self.new_flow(), gateway4_id, gateway3_id))

        # Create Sequence Flows
        for fid, src, tgt in flow_map:
            self._create_sequence_flow(fid, src, tgt)

        print("plugin flow: main edges connected")

        return flow_map

    def _connect_agentic_flows(self, start_node: str):
        """Creates a sequence flow for agentic chains. Connecting the chains will be separately."""
        chain = self.inserted_chains[start_node]

        # if there is a chain for this start node, connect it
        flow_map = []
        if len(chain) > 0:
            self.chain_heads.append(chain[0])
            self.chain_ends.append(chain[-1])  # ???

            if self.chain_level == 0:
                flow_map.append((self.new_flow(), self.start_id, chain[0]))

            entry_gateway_id = ""
            for i in range(len(chain) - 1):
                flow_map.append((self.new_flow(), chain[i], chain[i + 1]))

                # get current entry gateway
                if chain[i].endswith("gateway_entry"):
                    entry_gateway_id = chain[i]

                # connect satisfied gateway with last entry gateway
                if chain[i].endswith("gateway_satisfied") and entry_gateway_id != "":
                    flow_map.append((self.new_flow(), chain[i], entry_gateway_id))
                    entry_gateway_id = ""

            if chain[i + 1].endswith("gateway_satisfied") and entry_gateway_id != "":
                flow_map.append((self.new_flow(), chain[i + 1], entry_gateway_id))

            # Create Sequence Flows
            for fid, src, tgt in flow_map:
                self._create_sequence_flow(fid, src, tgt)

            print("agentic flow: main edges connected")

        return flow_map

    def _connect_placeholder_flows(self, start_node, results_target: str | None = None):
        """
        Creates a sequence flow for placeholder chains. Connecting the chains will be separately.

        :param results_target: Element after the results are set, defaults to the
            "Analyze Results" user task.
        """
        chain = self.inserted_chains[start_node]
        human_id = self.human_tasks[start_node]
        altend1_id = self.alt_ends[start_node][0]
        altend2_id = self.alt_ends[start_node][-1]
        analyzefailedjob_id = self.fail_job_tasks[start_node]
        analyzefailedtransf_id = self.fail_transf_tasks[start_node]
        updatevars_id = self.update_tasks[start_node]

        (
            setvars1_id,
            backendreq_id,
            gateway1_id,
            pollstat_id,
            gateway2_id,
            retrievecirc_id,
            createdeploym_id,
            exejob_id,
            gateway3_id,
            getjobres_id,
            gateway4_id,
            setvars2_id,
        ) = chain

        self.chain_heads.append(chain[0])
        self.chain_ends.append(self.human_tasks[start_node])

        flow_map = []

        if self.chain_level == 0:
            flow_map.append((self.new_flow(), self.start_id, setvars1_id))

        flow_map.append((self.new_flow(), setvars1_id, backendreq_id))
        flow_map.append((self.new_flow(), backendreq_id, gateway1_id))
        flow_map.append((self.new_flow(), gateway1_id, pollstat_id))
        flow_map.append((self.new_flow(), pollstat_id, gateway2_id))
        flow_map.append((self.new_flow(), gateway2_id, retrievecirc_id))
        flow_map.append((self.new_flow(), gateway2_id, updatevars_id))
        flow_map.append((self.new_flow(), updatevars_id, gateway1_id))
        flow_map.append((self.new_flow(), retrievecirc_id, createdeploym_id))
        flow_map.append((self.new_flow(), createdeploym_id, exejob_id))
        flow_map.append((self.new_flow(), exejob_id, gateway3_id))
        flow_map.append((self.new_flow(), gateway3_id, getjobres_id))
        flow_map.append((self.new_flow(), getjobres_id, gateway4_id))
        flow_map.append((self.new_flow(), gateway4_id, setvars2_id))
        flow_map.append((self.new_flow(), setvars2_id, results_target or human_id))
        flow_map.append((self.new_flow(), gateway4_id, gateway3_id))
        flow_map.append((self.new_flow(), gateway4_id, analyzefailedjob_id))
        flow_map.append((self.new_flow(), analyzefailedjob_id, altend2_id))
        flow_map.append((self.new_flow(), gateway2_id, analyzefailedtransf_id))
        flow_map.append((self.new_flow(), analyzefailedtransf_id, altend1_id))

        # Create Sequence Flows
        for fid, src, tgt in flow_map:
            self._create_sequence_flow(fid, src, tgt)

        print("placeholder flow: main edges connected")

        return flow_map

    def _connect_standard_flows(self, start_node):
        """Creates a sequence flow for standard chains. Connecting the chains will be separately."""
        chain = self.inserted_chains[start_node]
        human_id = self.human_tasks[start_node]
        altend2_id = self.alt_ends[start_node][-1]
        analyzefailedjob_id = self.fail_job_tasks[start_node]

        (
            setcirc_id,
            createdeploym_id,
            exejob_id,
            gateway3_id,
            getjobres_id,
            gateway4_id,
            setvars2_id,
        ) = chain

        self.chain_heads.append(chain[0])
        self.chain_ends.append(self.human_tasks[start_node])

        flow_map = []

        if self.chain_level == 0:
            flow_map.append((self.new_flow(), self.start_id, setcirc_id))

        flow_map.append((self.new_flow(), setcirc_id, createdeploym_id))
        flow_map.append((self.new_flow(), createdeploym_id, exejob_id))
        flow_map.append((self.new_flow(), exejob_id, gateway3_id))
        flow_map.append((self.new_flow(), gateway3_id, getjobres_id))
        flow_map.append((self.new_flow(), getjobres_id, gateway4_id))
        flow_map.append((self.new_flow(), gateway4_id, setvars2_id))
        flow_map.append((self.new_flow(), setvars2_id, human_id))
        flow_map.append((self.new_flow(), gateway4_id, analyzefailedjob_id))
        flow_map.append((self.new_flow(), analyzefailedjob_id, altend2_id))
        flow_map.append((self.new_flow(), gateway4_id, gateway3_id))

        # Create Sequence Flows
        for fid, src, tgt in flow_map:
            self._create_sequence_flow(fid, src, tgt)

        print("standard flow: main edges connected")

        return flow_map

    def _create_diagram(self):
        """Generates the BPMNDI Diagram section with shapes and edges."""

        def add_shape(
            eid: str,
            x: int,
            y: int,
            w: int,
            h: int,
            further_attr: dict[str, str] = None,
        ):
            attr = {"id": f"{eid}_di", "bpmnElement": eid, "isMarkerVisible": "true"}
            if further_attr is not None:
                attr.update(further_attr)
            shape = ET.SubElement(
                plane,
                self.qn(BPMNDI_NS, "BPMNShape"),
                attr,
            )
            ET.SubElement(
                shape,
                self.qn(DC_NS, "Bounds"),
                x=str(x),
                y=str(y),
                width=str(w),
                height=str(h),
            )

        def add_waypoint(edge, x: int, y: int):
            ET.SubElement(
                edge, self.qn(DI_NS, "waypoint"), x=str(int(x)), y=str(int(y))
            )

        def add_orthogonal_waypoints(
            edge,
            sx: int,
            sy: int,
            tx: int,
            ty: int,
            route: str = "hv",
            up_offset: int = 40,
            pre_target_drop: int = 12,
        ):
            """
            Adds orthogonal waypoints if needed for pretty edges
            "hv": horizontal then vertical
            "vh": vertical then horizontal
            "up-left-down": start -> up -> left/right -> down -> target
            "down-left-down": start (bottom) -> down into the gap between the rows ->
                left -> down -> target (top), for a flow to the start of the next row
            """

            if route == "down-left-down":
                gap_y = (sy + ty) // 2
                add_waypoint(edge, sx, sy)
                add_waypoint(edge, sx, gap_y)
                add_waypoint(edge, tx, gap_y)
                add_waypoint(edge, tx, ty)
                return

            # check first if up-left-down is required
            if route == "up-left-down":
                bend_y = min(sy, ty) - up_offset
                pre_target_y = ty - pre_target_drop

                add_waypoint(edge, sx, sy)
                add_waypoint(edge, sx, bend_y)
                add_waypoint(edge, tx, bend_y)
                add_waypoint(edge, tx, pre_target_y)
                add_waypoint(edge, tx, ty)
                return

            # already straight
            if sx == tx or sy == ty:
                add_waypoint(edge, sx, sy)
                add_waypoint(edge, tx, ty)
                return

            if route == "vh":
                add_waypoint(edge, sx, sy)
                add_waypoint(edge, sx, ty)
                add_waypoint(edge, tx, ty)
                return

            # default "hv"
            add_waypoint(edge, sx, sy)
            add_waypoint(edge, tx, sy)
            add_waypoint(edge, tx, ty)

        diagram = ET.SubElement(
            self.defs, self.qn(BPMNDI_NS, "BPMNDiagram"), {"id": "BPMNDiagram_1"}
        )
        # determine process suffix
        if self.containsPlaceholder:
            suffix = "contains_placeholder"
        else:
            suffix = "no_placeholder"
        plane = ET.SubElement(
            diagram,
            self.qn(BPMNDI_NS, "BPMNPlane"),
            {"id": "BPMNPlane_1", "bpmnElement": f"Process_{self.process_id}_{suffix}"},
        )

        # Put together all positions
        merged_positions = {}
        for positions in self.task_positions_per_node.values():
            merged_positions.update(positions)

        # Collect all real BPMN element ids (Tasks, Gateways, Events)
        valid_bpmn_ids = {el.attrib["id"] for el in self.process.findall(".//*[@id]")}

        # End Event X/Y - calculated based on last task
        # Find max X task
        last_x, last_y = BPMN_START_X, BPMN_START_Y
        if merged_positions:
            last_task_id = max(merged_positions.items(), key=lambda kv: kv[1][0])[0]
            last_x, last_y = merged_positions[last_task_id]
        end_x = last_x + BPMN_TASK_WIDTH + BPMN_GAP_X
        end_y = last_y + (BPMN_TASK_HEIGHT // 2) - 18
        if self.is_agentic_flow:
            end_y = BPMN_START_Y

        # Start/End Shape
        add_shape(
            self.start_id,
            BPMN_START_X,
            BPMN_START_Y,
            BPMN_EVENT_WIDTH,
            BPMN_EVENT_HEIGHT,
        )
        add_shape(self.end_id, end_x, end_y, BPMN_EVENT_WIDTH, BPMN_EVENT_HEIGHT)

        # Shapes for all BPMN-elements
        for eid, (x, y) in merged_positions.items():
            if eid not in valid_bpmn_ids:
                continue
            if "_gateway_" in eid:
                add_shape(eid, x, y, BPMN_GW_WIDTH, BPMN_GW_HEIGHT)
            elif eid in self.alt_end_event_ids:
                add_shape(eid, x, y, BPMN_EVENT_WIDTH, BPMN_EVENT_HEIGHT)
            elif "AI_Agent" in eid:
                base_eid = eid.rsplit("_AI_Agent", 1)[0]
                corresponding_sub_process_keys = [
                    k for k in self.sub_processes if k.startswith(base_eid)
                ]  # filter correct sub-processes of this AI Agent Task
                number_of_sub_processes = len(corresponding_sub_process_keys)
                width = (
                    BPMN_AGENT_WIDTH_BASE
                    + BPMN_AGENT_WIDHT_GAP * (number_of_sub_processes - 1)
                    + BPMN_TASK_WIDTH * number_of_sub_processes
                )
                add_shape(
                    eid, x, y, width, BPMN_AGENT_HEIGHT, {"isExpanded": "true"}
                )  # AI Agent Shape
                for i, sub_process in enumerate(corresponding_sub_process_keys):
                    x_sub = (
                        x
                        + BPMN_AGENT_WIDTH_BASE / 2
                        + i * (BPMN_TASK_WIDTH + BPMN_AGENT_WIDHT_GAP)
                    )
                    y_sub = y + 50
                    add_shape(
                        sub_process, x_sub, y_sub, BPMN_TASK_WIDTH, BPMN_TASK_HEIGHT
                    )
            else:
                add_shape(eid, x, y, BPMN_TASK_WIDTH, BPMN_TASK_HEIGHT)

        # Gather all flows of the whole diagram
        all_flows = []
        for flow_map in self.flow_map_per_node.values():
            all_flows.extend(flow_map)
        # Cross-Chain-Flows too
        cross_chain_flows = getattr(self, "cross_chain_flows", [])
        all_flows.extend(cross_chain_flows)

        if hasattr(self, "flow_map"):
            all_flows.extend(self.flow_map)

        def get_center(eid: str, mode: str) -> tuple[int, int]:
            x, y = merged_positions.get(eid, (0, 0))
            w, h = BPMN_TASK_WIDTH, BPMN_TASK_HEIGHT
            if "_gateway_" in eid:
                w, h = BPMN_GW_WIDTH, BPMN_GW_HEIGHT
            if eid == self.start_id:
                x, y, w, h = (
                    BPMN_START_X,
                    BPMN_START_Y,
                    BPMN_EVENT_WIDTH,
                    BPMN_EVENT_HEIGHT,
                )
            elif eid == self.end_id:
                x, y, w, h = end_x, end_y, BPMN_EVENT_WIDTH, BPMN_EVENT_HEIGHT
            elif eid in self.alt_end_event_ids:
                w, h = BPMN_EVENT_WIDTH, BPMN_EVENT_HEIGHT
            elif "AI_Agent" in eid:
                h = BPMN_AGENT_HEIGHT
                base_eid = eid.rsplit("_AI_Agent", 1)[0]
                corresponding_sub_process_keys = [
                    k for k in self.sub_processes if k.startswith(base_eid)
                ]  # filter correct sub-processes of this AI Agent Task
                number_of_sub_processes = len(corresponding_sub_process_keys)
                w = (
                    BPMN_AGENT_WIDTH_BASE
                    + BPMN_AGENT_WIDHT_GAP * (number_of_sub_processes - 1)
                    + BPMN_TASK_WIDTH * number_of_sub_processes
                )

            if mode == "bottom":
                return x + w // 2, y + h
            if mode == "top":
                return x + w // 2, y
            if mode == "left":
                return x, y + h // 2
            if mode == "right":
                return x + w, y + h // 2
            return x + w // 2, y + h // 2

        loop_entries = {(gw, first) for gw, first, _ in self.loops.values()}
        loop_backs = {(last, gw) for gw, _, last in self.loops.values()}
        loop_backs |= self.qaoa_loop_backs  # drawn above the chain like loops

        for fid, src, tgt in all_flows:
            edge = ET.SubElement(
                plane,
                self.qn(BPMNDI_NS, "BPMNEdge"),
                {"id": f"{fid}_di", "bpmnElement": fid},
            )

            # Custom-Docking
            if (src, tgt) in loop_entries:
                mode_src = "bottom"
                mode_tgt = "left"
            elif (src, tgt) in loop_backs:
                mode_src = "top"
                mode_tgt = "top"
            elif src.endswith("_human") and tgt.endswith("_set_circuit"):
                mode_src = "bottom"
                mode_tgt = "top"
            elif src.endswith("_human") and tgt.endswith("_set_vars_1"):
                mode_src = "bottom"
                mode_tgt = "top"
            elif src.endswith("_gateway_4") and tgt.endswith("_analyze_failed_job"):
                mode_src = "bottom"
                mode_tgt = "left"
            elif "_gateway_" in src and "_gateway_" in tgt:
                mode_src = "top"
                mode_tgt = "top"
            elif src.endswith("_gateway_2") and tgt.endswith("_update_vars"):
                mode_src = "top"
                mode_tgt = "right"
            elif src.endswith("_update_vars") and tgt.endswith("_gateway_1"):
                mode_src = "left"
                mode_tgt = "top"
            elif src.endswith("_gateway_2") and tgt.endswith("_analyze_failed_transf"):
                mode_src = "bottom"
                mode_tgt = "left"
            else:
                # Normal BPMN-order
                mode_src = "right"
                mode_tgt = "left"

            # flow to a task further left in a lower row (the next chain): leave at the
            # bottom and enter from the top instead of crossing the tasks of the rows
            wraps_to_next_row = (
                mode_src == "right"
                and mode_tgt == "left"
                and get_center(tgt, "left")[0] < get_center(src, "right")[0]
                and get_center(tgt, "top")[1] > get_center(src, "bottom")[1]
            )
            if wraps_to_next_row:
                mode_src = "bottom"
                mode_tgt = "top"

            sx, sy = get_center(src, mode_src)
            tx, ty = get_center(tgt, mode_tgt)

            route = "hv"
            # Custom-Edges
            if wraps_to_next_row:
                route = "down-left-down"
            elif (src, tgt) in loop_entries:
                route = "vh"
            elif (src, tgt) in loop_backs:
                route = "up-left-down"
            elif src.endswith("_gateway_4") and tgt.endswith("_gateway_3"):
                route = "up-left-down"
            elif src.endswith("_gateway_4") and tgt.endswith("_analyze_failed_job"):
                route = "vh"
            elif src.endswith("_gateway_2") and tgt.endswith("_update_vars"):
                route = "vh"
            elif src.endswith("_gateway_2") and tgt.endswith("_analyze_failed_transf"):
                route = "vh"
            elif src.endswith("_gateway_satisfied") and tgt.endswith("_gateway_entry"):
                route = "up-left-down"  # for agentic flow

            if self.is_agentic_flow:
                offset = 80  # bigger up-offset since agentic nodes are bigger
            elif (src, tgt) in self.qaoa_loop_backs:
                # above the "Update Variables" task of the placeholder chain
                offset = 2 * BPMN_TASK_HEIGHT
            else:
                offset = 40
            if src.endswith("feedback") or tgt.endswith("feedback"):
                print("EDGE", fid, src, tgt)
                print(sx, sy, tx, ty)
                print(route)
            add_orthogonal_waypoints(
                edge, sx, sy, tx, ty, route=route, up_offset=offset
            )

        print("global diagram created (all flows, incl. cross-chain)")

    def _create_subprocess_diagrams(self):
        """Generates the BPMNDI Diagram section with shapes and edges."""

        def add_shape(eid: str, x: int, y: int, w: int, h: int, plane):
            shape = ET.SubElement(
                plane,
                self.qn(BPMNDI_NS, "BPMNShape"),
                {
                    "id": f"{eid}_di",
                    "bpmnElement": eid,
                    "isMarkerVisible": "true",
                },
            )
            ET.SubElement(
                shape,
                self.qn(DC_NS, "Bounds"),
                x=str(x),
                y=str(y),
                width=str(w),
                height=str(h),
            )

        for node_id in self.sub_processes.keys():
            diagram = ET.SubElement(
                self.defs,
                self.qn(BPMNDI_NS, "BPMNDiagram"),
                {"id": f"BPMNDiagram_1_{node_id}"},
            )
            plane = ET.SubElement(
                diagram,
                self.qn(BPMNDI_NS, "BPMNPlane"),
                {"id": f"BPMNPlane_1_{node_id}", "bpmnElement": node_id},
            )

            # Put together all positions
            merged_positions = self.task_positions_per_node_per_subprocess[node_id]
            # for positions in self.task_positions_per_node_per_subprocess[node_id]:
            #     merged_positions.update(positions)

            # Collect all real BPMN element ids (Tasks, Gateways, Events)
            valid_bpmn_ids = {
                el.attrib["id"] for el in self.process.findall(".//*[@id]")
            }

            # End Event X/Y - calculated based on last task
            # Find max X task
            last_x, last_y = BPMN_START_X, BPMN_START_Y
            if merged_positions:
                last_task_id = max(merged_positions.items(), key=lambda kv: kv[1][0])[0]
                last_x, last_y = merged_positions[last_task_id]
            end_x = last_x + BPMN_TASK_WIDTH + BPMN_GAP_X
            end_y = last_y + (BPMN_TASK_HEIGHT // 2) - 18

            # Start/End Shape
            # add_shape(self.start_id, BPMN_START_X, BPMN_START_Y, BPMN_EVENT_WIDTH, BPMN_EVENT_HEIGHT)
            # add_shape(self.end_id, end_x, end_y, BPMN_EVENT_WIDTH, BPMN_EVENT_HEIGHT)

            # Shapes for all BPMN-elements

            for eid, (x, y) in merged_positions.items():
                if eid not in valid_bpmn_ids:
                    continue
                if "_gateway_" in eid:
                    add_shape(eid, x, y, BPMN_GW_WIDTH, BPMN_GW_HEIGHT, plane)
                elif eid in self.alt_end_event_ids:
                    add_shape(eid, x, y, BPMN_EVENT_WIDTH, BPMN_EVENT_HEIGHT, plane)
                elif "Start_" in eid:
                    add_shape(eid, x, y, BPMN_EVENT_WIDTH, BPMN_EVENT_HEIGHT, plane)
                elif "End_" in eid:
                    add_shape(eid, x, y, BPMN_EVENT_WIDTH, BPMN_EVENT_HEIGHT, plane)
                else:
                    add_shape(eid, x, y, BPMN_TASK_WIDTH, BPMN_TASK_HEIGHT, plane)

            # Gather all flows of the whole diagram
            all_flows = self.flow_map_per_subprocess[node_id]
            # for flow_map in self.flow_map_per_subprocess[node_id]:
            #     all_flows.extend(flow_map)
            # Cross-Chain-Flows too
            # cross_chain_flows = getattr(self, "cross_chain_flows", [])
            # all_flows.extend(cross_chain_flows)

            # if hasattr(self, "flow_map"):
            #     all_flows.extend(self.flow_map)

            def get_center(eid: str, mode: str) -> tuple[int, int]:
                x, y = merged_positions.get(eid, (0, 0))
                w, h = BPMN_TASK_WIDTH, BPMN_TASK_HEIGHT
                if "_gateway_" in eid:
                    w, h = BPMN_GW_WIDTH, BPMN_GW_HEIGHT
                if "Start_" in eid:
                    w, h = BPMN_EVENT_WIDTH, BPMN_EVENT_HEIGHT
                elif "End_" in eid:
                    w, h = BPMN_EVENT_WIDTH, BPMN_EVENT_HEIGHT
                elif eid in self.alt_end_event_ids:
                    w, h = BPMN_EVENT_WIDTH, BPMN_EVENT_HEIGHT
                if mode == "bottom":
                    return x + w // 2, y + h
                if mode == "top":
                    return x + w // 2, y
                if mode == "left":
                    return x, y + h // 2
                if mode == "right":
                    return x + w, y + h // 2
                return x + w // 2, y + h // 2

            # Optional: Might reuse it later
            top_dock_sources = set()
            bottom_dock_sources = set()
            top_dock_targets = set()
            left_dock_sources = set()
            right_dock_targets = set()

            for fid, src, tgt in all_flows:
                edge = ET.SubElement(
                    plane,
                    self.qn(BPMNDI_NS, "BPMNEdge"),
                    {"id": f"{fid}_di", "bpmnElement": fid},
                )

                # Custom-Docking
                if src.endswith("_human") and tgt.endswith("_set_circuit"):
                    mode_src = "bottom"
                    mode_tgt = "top"
                elif src.endswith("_human") and tgt.endswith("_set_vars_1"):
                    mode_src = "bottom"
                    mode_tgt = "top"
                elif src.endswith("_gateway_4") and tgt.endswith("_analyze_failed_job"):
                    mode_src = "bottom"
                    mode_tgt = "left"
                elif "_gateway_" in src and "_gateway_" in tgt:
                    mode_src = "top"
                    mode_tgt = "top"
                elif src.endswith("_gateway_2") and tgt.endswith("_update_vars"):
                    mode_src = "top"
                    mode_tgt = "right"
                elif src.endswith("_update_vars") and tgt.endswith("_gateway_1"):
                    mode_src = "left"
                    mode_tgt = "top"
                elif src.endswith("_gateway_2") and tgt.endswith(
                    "_analyze_failed_transf"
                ):
                    mode_src = "bottom"
                    mode_tgt = "top"
                else:
                    # Normal BPMN-order
                    mode_src = "right"
                    mode_tgt = "left"

                sx, sy = get_center(src, mode_src)
                tx, ty = get_center(tgt, mode_tgt)

                ET.SubElement(
                    edge, self.qn(DI_NS, "waypoint"), x=str(int(sx)), y=str(int(sy))
                )

                if "_gateway_" in src and "_gateway_" in tgt:
                    ET.SubElement(
                        edge,
                        self.qn(DI_NS, "waypoint"),
                        x=str(int(sx)),
                        y=str(int(sy) - 35),
                    )
                    ET.SubElement(
                        edge,
                        self.qn(DI_NS, "waypoint"),
                        x=str(int(tx)),
                        y=str(int(ty) - 35),
                    )
                ET.SubElement(
                    edge, self.qn(DI_NS, "waypoint"), x=str(int(tx)), y=str(int(ty))
                )

        print("subprocess diagrams created (all flows, incl. cross-chain)")

    def connect_chains(self):
        """Connects multiple chains."""
        self.cross_chain_flows = []
        for i in range(len(self.chain_ends)):
            if i + 1 < len(self.chain_heads):
                fid = self.new_flow()
                self._create_sequence_flow(
                    fid, self.chain_ends[i], self.chain_heads[i + 1]
                )
                self.cross_chain_flows.append(
                    (fid, self.chain_ends[i], self.chain_heads[i + 1])
                )
            else:
                last = self.chain_ends[i]
                # quantum chains already end with a user task, service tasks and loops do not
                if last in self.service_task_ids or any(
                    last == gateway_id for gateway_id, _, _ in self.loops.values()
                ):
                    self._create_final_user_task(last)
                    fid = self.new_flow()
                    self._create_sequence_flow(fid, last, self.final_user_task_id)
                    self.cross_chain_flows.append((fid, last, self.final_user_task_id))
                    last = self.final_user_task_id
                fid = self.new_flow()
                self._create_sequence_flow(fid, last, self.end_id)
                self.cross_chain_flows.append((fid, last, self.end_id))

        print("chains connected")

    def _create_final_user_task(self, previous_task_id: str) -> None:
        """
        Creates the user task before the end event, placed right of the last task.
        In Camunda 7 it shows the outputs of the python implementations.
        """
        task = ET.SubElement(
            self.process,
            self.qn(BPMN2_NS, "userTask"),
            {"id": self.final_user_task_id, "name": "Analyze Results"},
        )
        ext = ET.SubElement(task, self.qn(BPMN2_NS, "extensionElements"))
        if self.is_agentic_flow:  # camunda 8
            ET.SubElement(ext, self.qn(ZEEBE_NS, "userTask"), {})
        else:  # camunda 7
            form = ET.SubElement(ext, self.qn(CAMUNDA_NS, "formData"))
            outputs: list[str] = []
            for node_id, node in self.all_nodes.items():
                if is_python_implementation(node):
                    for name in self._python_interface(node_id).outputs:
                        if name not in outputs:
                            outputs.append(name)
            for name in outputs:
                field = ET.SubElement(
                    form,
                    self.qn(CAMUNDA_NS, "formField"),
                    {"id": name, "label": name, "type": "string"},
                )
                validation = ET.SubElement(field, self.qn(CAMUNDA_NS, "validation"))
                ET.SubElement(
                    validation, self.qn(CAMUNDA_NS, "constraint"), {"name": "readonly"}
                )

        positions = [
            pos
            for chain_positions in self.task_positions_per_node.values()
            for pos in chain_positions.values()
        ]
        max_x = max((x for x, _ in positions), default=BPMN_START_X)
        _, y = next(
            (
                chain_positions[previous_task_id]
                for chain_positions in self.task_positions_per_node.values()
                if previous_task_id in chain_positions
            ),
            (0, BPMN_CHAIN_Y_BASE),
        )
        self.task_positions_per_node[self.final_user_task_id] = {
            self.final_user_task_id: (max_x + BPMN_TASK_WIDTH + BPMN_GAP_X, y)
        }

    def _create_start_event(self) -> None:
        """Creates the Start Event and configures its form fields."""
        start_event = ET.SubElement(
            self.process, self.qn(BPMN2_NS, "startEvent"), {"id": self.start_id}
        )
        self.start_form = None
        if self.is_agentic_flow:
            ext = ET.SubElement(start_event, self.qn(BPMN2_NS, "extensionElements"))
            ET.SubElement(
                ext,
                self.qn(ZEEBE_NS, "formDefinition"),
                {"formId": "ai-agent-chat-initial-request"},
            )
        else:
            ext = ET.SubElement(start_event, self.qn(BPMN2_NS, "extensionElements"))
            form = ET.SubElement(ext, self.qn(CAMUNDA_NS, "formData"))
            self.start_form = form
            ET.SubElement(
                form,
                self.qn(CAMUNDA_NS, "formField"),
                {
                    "id": "ipAdress",
                    "label": "IP Address",
                    "type": "string",
                    "defaultValue": "",
                },
            )
            ET.SubElement(
                form,
                self.qn(CAMUNDA_NS, "formField"),
                {
                    "id": "qunicornPort",
                    "label": "Qunicorn Endpoint Port",
                    "type": "string",
                    "defaultValue": "8080",
                },
            )
            ET.SubElement(
                form,
                self.qn(CAMUNDA_NS, "formField"),
                {
                    "id": "backendPort",
                    "label": "Leqo-Backend Endpoint Port",
                    "type": "string",
                    "defaultValue": "8000",
                },
            )
            ET.SubElement(
                form,
                self.qn(CAMUNDA_NS, "formField"),
                {
                    "id": "pluginPort",
                    "label": "QHAna Plugin Endpoint Port",
                    "type": "string",
                    "defaultValue": "5005",
                },
            )

            if self.placeholder_values:
                for placeholder in self.placeholder_values:
                    ET.SubElement(
                        form,
                        self.qn(CAMUNDA_NS, "formField"),
                        {
                            "id": placeholder,
                            "label": placeholder,
                            "type": "string",
                            "defaultValue": "",
                        },
                    )

    def _create_end_event(self) -> None:
        """Creates the End Event."""
        ET.SubElement(self.process, self.qn(BPMN2_NS, "endEvent"), {"id": self.end_id})

    def _analyze_graph(self) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
        """Analyzes the graph to build adjacency maps."""
        incoming, outgoing = defaultdict(list), defaultdict(list)
        for src, tgt in self.edges:
            outgoing[src].append(tgt)
            incoming[tgt].append(src)
        return incoming, outgoing

    def _create_exclusive_gateway(self, gateway_id: str, name: str = "") -> None:
        """Creates an Exclusive Gateway element."""
        attrs = {"id": gateway_id, "name": name}
        ET.SubElement(self.process, self.qn(BPMN2_NS, "exclusiveGateway"), attrs)

    def _place_gateway_between(
        self,
        left_id: str,
        right_id: str,
        gateway_id: str,
        positions: dict[str, tuple[int, int]],
    ):
        lx, ly = positions[left_id]
        rx, _ = positions[right_id]

        gx = (
            lx
            + BPMN_TASK_WIDTH
            + ((rx - (lx + BPMN_TASK_WIDTH)) // 2)
            - BPMN_GW_WIDTH // 2
        )
        gy = ly + BPMN_TASK_HEIGHT // 2 - BPMN_GW_HEIGHT // 2

        positions[gateway_id] = (gx, gy)

    def _create_service_task(
        self,
        task_id: str,
        name: str,
        connector_payload_script: str | None = None,
        connector_output_parameters: list = None,
        extra_inputs: dict[str, str] | None = None,
        extra_input_maps: dict[str, dict[str, str]] | None = None,
        extra_outputs: dict[str, str] | None = None,
        async_after: bool = True,
        exclusive: bool = False,
        method: str = "POST",
        url: str = None,
    ) -> None:
        """Creates a Service Task with Camunda connector configuration."""
        attrs = {"id": task_id, "name": name}
        if not self.is_agentic_flow:  # only add if camunda 7
            attrs[self.qn(CAMUNDA_NS, "asyncAfter")] = (
                "true" if async_after else "false"
            )
            attrs[self.qn(CAMUNDA_NS, "exclusive")] = "true" if exclusive else "false"
        task = ET.SubElement(self.process, self.qn(BPMN2_NS, "serviceTask"), attrs)

        ext = ET.SubElement(task, self.qn(BPMN2_NS, "extensionElements"))
        connector = ET.SubElement(ext, self.qn(CAMUNDA_NS, "connector"))
        io = ET.SubElement(connector, self.qn(CAMUNDA_NS, "inputOutput"))

        # method
        ET.SubElement(
            io, self.qn(CAMUNDA_NS, "inputParameter"), {"name": "method"}
        ).text = method

        # header
        headers = ET.SubElement(
            io, self.qn(CAMUNDA_NS, "inputParameter"), {"name": "headers"}
        )
        header_map = ET.SubElement(headers, self.qn(CAMUNDA_NS, "map"))
        # standard entry
        header_entries = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if extra_input_maps and "headers" in extra_input_maps:
            header_entries.update(extra_input_maps["headers"])
        for k, v in header_entries.items():
            ET.SubElement(header_map, self.qn(CAMUNDA_NS, "entry"), {"key": k}).text = v

        # url
        ET.SubElement(
            io, self.qn(CAMUNDA_NS, "inputParameter"), {"name": "url"}
        ).text = url

        # extra inputs
        if extra_inputs:
            for k, v in extra_inputs.items():
                ET.SubElement(
                    io, self.qn(CAMUNDA_NS, "inputParameter"), {"name": k}
                ).text = v

        # payload param
        if connector_payload_script:
            payload_param = ET.SubElement(
                io, self.qn(CAMUNDA_NS, "inputParameter"), {"name": "payload"}
            )
            script = ET.SubElement(
                payload_param, self.qn(CAMUNDA_NS, "script"), {"scriptFormat": "groovy"}
            )
            script.text = connector_payload_script

        # output
        for param in connector_output_parameters:
            out_param = ET.SubElement(
                io, self.qn(CAMUNDA_NS, "outputParameter"), {"name": param["name"]}
            )
            script = ET.SubElement(
                out_param,
                self.qn(CAMUNDA_NS, "script"),
                {"scriptFormat": param.get("scriptFormat", "groovy")},
            )
            script.text = param["script"]

        # extra output params
        if extra_outputs:
            for k, v in extra_outputs.items():
                out_param = ET.SubElement(
                    io, self.qn(CAMUNDA_NS, "outputParameter"), {"name": k}
                )
                script = ET.SubElement(
                    out_param, self.qn(CAMUNDA_NS, "script"), {"scriptFormat": "groovy"}
                )
                script.text = v

        ET.SubElement(
            connector, self.qn(CAMUNDA_NS, "connectorId")
        ).text = "http-connector"

    def _create_agentic_process(
        self, task_id: str, name: str, mapping: list[list[str]], node_id: str
    ) -> None:
        # main agentic process
        attrs = {
            "id": task_id,
            "name": name,
            "zeebe:modelerTemplate": "io.camunda.connectors.agenticai.aiagent.jobworker.v1",
            "zeebe:modelerTemplateVersion": "5",
            "zeebe:modelerTemplateIcon": GroovyScript.AGENTIC_MODELER_TEMPLATE_ICON,
        }

        adhocSubProcess = ET.SubElement(
            self.process, self.qn(BPMN2_NS, "adHocSubProcess"), attrs
        )
        ext = ET.SubElement(adhocSubProcess, self.qn(BPMN2_NS, "extensionElements"))
        ET.SubElement(
            ext,
            self.qn(ZEEBE_NS, "adHoc"),
            {
                "outputCollection": "toolCallResults",
                "outputElement": "={&#10;  id: toolCall._meta.id,&#10;  name: toolCall._meta.name,&#10;  content: toolCallResult&#10;}",
            },
        )
        ET.SubElement(
            ext,
            self.qn(ZEEBE_NS, "taskDefinition"),
            {"type": "io.camunda.agenticai:aiagent-job-worker:1", "retries": "3"},
        )
        ioMapping = ET.SubElement(ext, self.qn(ZEEBE_NS, "ioMapping"))
        input_sources = [
            "openaiCompatible",
            "http://host.docker.internal:11434/v1",
            "gpt-oss:20b",
            "\"You are a helpful, generic chat agent which can answer a wide amount of questions based on your knowledge and an optional set of available tools.\nIf tools are provided, you should prefer them instead of guessing an answer. You can call the same tool multiple times by providing different input values. Don't guess any tools which were not explicitely configured. If no tool matches the request, try to generate an answer. If you're not able to find a good answer, return with a message stating why you're not able to.\nIf you are prompted to interact with a person, never guess contact details, but use available user/person lookup tools instead and return with an error if you're not able to look up appropriate data.\nThinking, step by step, before you execute your tools, you think using the template `<thinking><context></context><reflection></reflection></thinking>`\"",
            "=if (is defined(followUpInput)) then followUpInput else inputText",
            "=if (is defined(followUpInput) or is defined(followUpDocuments)) then followUpDocuments else inputDocuments",
            "=agent.context",
            "in-process",
            "=20",
            "=20",
            "WAIT_FOR_TOOL_CALL_RESULTS",
            "text",
            "=false",
            "=false",
            "=true",
        ]
        input_targets = [
            "provider.type",
            "provider.openaiCompatible.endpoint",
            "provider.openaiCompatible.model.model",
            "data.systemPrompt.prompt",
            "data.userPrompt.prompt",
            "data.userPrompt.documents",
            "agentContext",
            "data.memory.storage.type",
            "data.memory.contextWindowSize",
            "data.limits.maxModelCalls",
            "data.events.behavior",
            "data.response.format.type",
            "data.response.format.parseJson",
            "data.response.includeAssistantMessage",
            "data.response.includeAgentContext",
        ]
        assert len(input_sources) == len(input_targets)
        for src, tgt in zip(input_sources, input_targets):
            ET.SubElement(
                ioMapping, self.qn(ZEEBE_NS, "input"), {"source": src, "target": tgt}
            )
        ET.SubElement(
            ioMapping,
            self.qn(ZEEBE_NS, "output"),
            {"source": "=agent", "target": "agent"},
        )

        task_headers = ET.SubElement(ext, self.qn(ZEEBE_NS, "taskHeaders"))
        task_header_key_values = {
            "elementTemplateVersion": "5",
            "elementTemplateId": "io.camunda.connectors.agenticai.aiagent.jobworker.v1",
            "retryBackoff": "PT0S",
        }
        for k, v in task_header_key_values.items():
            ET.SubElement(
                task_headers, self.qn(ZEEBE_NS, "header"), {"key": k, "value": v}
            )

        # subprocesses: choices of agent,
        # e.g. if mapping = [[QAOA], [VQE]] then two subprocesses,
        # one for each QAOA and VQE

        inputs = self.get_inputs_from_model(node_id)
        for mapping_block in mapping:
            print("mapping block", mapping_block)
            self._create_mapping_subprocess(
                adhocSubProcess, node_id, mapping_block, inputs
            )

    def get_inputs_from_model(self, node_id: str):
        """Get inputs for node with specified node_id from edges with special logic for Finance domain profile."""
        model = json.loads(self.model_json)
        nodes = {node["id"]: node for node in model["nodes"]}

        # find all incoming edges with target node_id
        incoming_edges = []
        for edge in model["edges"]:
            source_id, _ = edge["source"]
            target_id, dest_index = edge["target"]
            if target_id == node_id:
                incoming_edges.append((dest_index, source_id))

        # sort by the connection order (target: [..., index])
        incoming_edges.sort(key=lambda x: x[0])

        inputs = {}

        # process connected source nodes
        for _, source_id in incoming_edges:
            source_node = nodes.get(source_id)
            if not source_node:
                continue

            props = source_node.get("propertyValues", {})
            label = source_node.get("label", "").lower()

            # rename risk factor
            if label == "risk factor":
                label = "reps"

            # if source has only one property, use the node label as the key
            if len(props) == 1:
                val = list(props.values())[0]
                # Convert numeric strings to actual numbers
                inputs[label] = int(val) if val.isdigit() else val
            else:
                # source has multiple properties (like Market Data)
                for k, v in props.items():
                    # ignore date properties
                    if "_date" in k:
                        continue

                    # count number of stocks
                    if k == "stocks":
                        stock_list = [s.strip().upper() for s in v.split(",")]
                        inputs["num_assets"] = len(stock_list)
                        inputs["stocks"] = stock_list
                    else:
                        inputs[k] = v

        # add static key-value pair with key "q"
        inputs["q"] = 0.5

        return inputs

    def _create_script_task(
        self,
        task_id: str,
        name: str,
        script_content: str,
        async_after: bool = False,
        exclusive: bool = False,
        result_variable: str = None,
        connector: bool = False,
        connector_id: str = "http-connector",
        connector_input_parameters: list = None,
        connector_output_parameters: list = None,
    ) -> None:
        """Creates a Script Task with Groovy script content and option for camunda connector"""
        attrs = {"id": task_id, "name": name, "scriptFormat": "groovy"}
        if async_after:
            attrs[self.qn(CAMUNDA_NS, "asyncAfter")] = "true"
        if exclusive:
            attrs[self.qn(CAMUNDA_NS, "exclusive")] = "true"
        if result_variable:
            attrs[self.qn(CAMUNDA_NS, "resultVariable")] = result_variable

        task = ET.SubElement(self.process, self.qn(BPMN2_NS, "scriptTask"), attrs)

        # connector/IO script
        if connector:
            ext = ET.SubElement(task, self.qn(BPMN2_NS, "extensionElements"))
            connector_el = ET.SubElement(ext, self.qn(CAMUNDA_NS, "connector"))
            io = ET.SubElement(connector_el, self.qn(CAMUNDA_NS, "inputOutput"))

            # input parameter
            if connector_input_parameters:
                for param in connector_input_parameters:
                    input_param = ET.SubElement(
                        io,
                        self.qn(CAMUNDA_NS, "inputParameter"),
                        {"name": param["name"]},
                    )
                    if "value" in param:
                        input_param.text = param["value"]
                    if "map" in param:
                        header_map = ET.SubElement(
                            input_param, self.qn(CAMUNDA_NS, "map")
                        )
                        for k, v in param["map"].items():
                            ET.SubElement(
                                header_map, self.qn(CAMUNDA_NS, "entry"), {"key": k}
                            ).text = v

            # output parameter
            if connector_output_parameters:
                for param in connector_output_parameters:
                    op = ET.SubElement(
                        io,
                        self.qn(CAMUNDA_NS, "outputParameter"),
                        {"name": param["name"]},
                    )
                    if "script" in param:
                        script = ET.SubElement(
                            op,
                            self.qn(CAMUNDA_NS, "script"),
                            {"scriptFormat": param.get("scriptFormat", "groovy")},
                        )
                        script.text = param["script"]
                    elif "value" in param:
                        op.text = param["value"]

            ET.SubElement(
                connector_el, self.qn(CAMUNDA_NS, "connectorId")
            ).text = connector_id

        # normal script
        ET.SubElement(task, self.qn(BPMN2_NS, "script")).text = script_content

    def _create_chain_common(
        self, start_node: str
    ) -> tuple[str, str, str, str, str, str]:
        """Creates the common sub-process chain (Deployment -> Execute -> Res -> Gateway)."""
        # IDs
        createdeploym_id = f"Task_{start_node}_create_deployment"
        exejob_id = f"Task_{start_node}_exe_job"
        getjobres_id = f"Task_{start_node}_get_job_res"
        setvars2_id = f"Task_{start_node}_set_vars_2"
        analyzefailedjob_id = f"Task_{start_node}_analyze_failed_job"
        gateway3_id = f"Task_{start_node}_gateway_3"
        gateway4_id = f"Task_{start_node}_gateway_4"
        human_task_id = f"Task_{start_node}_human"
        altend2_id = f"Task_{start_node}_alt_end_2"

        # Save IDs
        self.human_tasks[start_node] = human_task_id
        self.fail_job_tasks[start_node] = analyzefailedjob_id
        self.alt_ends[start_node].append(altend2_id)
        self.alt_end_event_ids.add(altend2_id)

        # Elements
        if not self.containsPlugin:
            self._create_service_task(
                createdeploym_id,
                "Create Deployment",
                async_after=True,
                exclusive=False,
                method="POST",
                url="http://${ipAdress}:${qunicornPort}/deployments/",
                extra_input_maps={
                    "headers": {
                        "Accept": "application/json",
                        "Content-Type": "application/json",
                    }
                },
                connector_payload_script=GroovyScript.PAYLOAD_CREATE_DEPLOYMENT_COMMON,
                connector_output_parameters=[
                    {
                        "name": "deploymentId",
                        "script": GroovyScript.OUTPUT_DEPLOYMENT_ID_COMMON,
                    },
                ],
            )

            self._create_service_task(
                exejob_id,
                "Execute Job",
                async_after=True,
                exclusive=False,
                method="POST",
                url="http://${ipAdress}:${qunicornPort}/jobs/",
                extra_input_maps={
                    "headers": {
                        "Accept": "application/json",
                        "Content-Type": "application/json",
                    }
                },
                connector_payload_script=GroovyScript.PAYLOAD_EXECUTE_JOB_COMMON,
                connector_output_parameters=[
                    {"name": "jobId", "script": GroovyScript.OUTPUT_JOB_ID_COMMON},
                ],
            )

            self._create_service_task(
                getjobres_id,
                "Get Job Results",
                async_after=True,
                exclusive=False,
                method="GET",
                url="http://${ipAdress}:${qunicornPort}/${jobId}",
                extra_input_maps={
                    "headers": {
                        "Accept": "application/json",
                        "Content-Type": "application/json",
                    }
                },
                connector_output_parameters=[
                    {
                        "name": "resultExecution",
                        "script": GroovyScript.OUTPUT_RESULT_EXECUTION_COMMON,
                    },
                    {
                        "name": "statusJob",
                        "script": GroovyScript.OUTPUT_STATUS_JOB_COMMON,
                    },
                ],
            )
            self._create_script_task(
                setvars2_id, "Set Variables", GroovyScript.SCRIPT_SET_VARS_COMMON
            )
        else:
            self._create_script_task(
                setvars2_id, "Set Variables", GroovyScript.SCRIPT_SET_VARS_CLUSTERING
            )

        ET.SubElement(
            self.process,
            self.qn(BPMN2_NS, "userTask"),
            {"id": human_task_id, "name": "Analyze Results"},
        )
        self._create_exclusive_gateway(
            gateway3_id
        )  # gateway_default_targets is always empty at this stage therefore there will be no default attribute
        self._create_exclusive_gateway(
            gateway4_id
        )  # gateway_default_targets is always empty at this stage therefore there will be no default attribute

        ET.SubElement(
            self.process,
            self.qn(BPMN2_NS, "userTask"),
            {"id": analyzefailedjob_id, "name": "Analyze Failed Job"},
        )
        ET.SubElement(
            self.process, self.qn(BPMN2_NS, "endEvent"), {"id": altend2_id, "name": ""}
        )

        return (
            createdeploym_id,
            exejob_id,
            getjobres_id,
            setvars2_id,
            gateway3_id,
            gateway4_id,
        )

    def _create_chain_standard(self, start_node: str) -> None:
        """Creates the standard execution chain (SetCircuit -> Common)."""
        setcirc_id = f"Task_{start_node}_set_circuit"

        # Common parts
        (
            createdeploym_id,
            exejob_id,
            getjobres_id,
            setvars2_id,
            gateway3_id,
            gateway4_id,
        ) = self._create_chain_common(start_node)

        # Specific parts
        self._create_script_task(
            setcirc_id,
            "Set Circuit",
            GroovyScript.SCRIPT_SET_CIRCUIT.format(qasmString=self.qasm_str),
            async_after=True,
            exclusive=True,
            result_variable="circuit",
        )

        self.inserted_chains[start_node] = (
            setcirc_id,
            createdeploym_id,
            exejob_id,
            gateway3_id,
            getjobres_id,
            gateway4_id,
            setvars2_id,
        )

    def _create_chain_agentic(self, start_node: str) -> None:
        """
        Creates the agentic execution chain for every operator node in quantum group
        (Gateway -> AI Agent -> User Feedback -> Satisfaction Gateway (Loop back or Exit)).
        """
        # multi_mapping_nodes = self.get_multi_mapping_nodes(start_node)
        inserted_nodes = []
        nodes = self.original_request.get("nodes", [])
        metadata = self.metadata
        for node in nodes:
            node_id = node.get("id")
            node_quantum_group = metadata.get(node_id).get("quantum_group")
            # only add operator nodes to the chain + nodes of the correct quantum group
            if (
                node.get("isDataType", True) == False
                and node_quantum_group == start_node
            ):
                mappings = node.get("mapping", [])
                label = node.get("label", "")
                print("node_id", node_id)
                print("mappings", mappings)

                entry_gw_id = f"Task_{node_id}_gateway_entry"
                agent_task_id = f"Task_{node_id}_AI_Agent"
                feedback_task_id = f"Task_{node_id}_user_feedback"
                satisfaction_gw_id = f"Task_{node_id}_gateway_satisfied"

                # print("mm_mappings", mm_mappings)
                shared_mapping_blocks, filtered_mm_mappings = (
                    self._find_and_remove_common_mapping_blocks(mappings)
                )

                # create elements
                # AI Agent process - exclusive gateway (entry) agentic node, user task (feedback), exclusive gateway (satisfied?)
                # only if there are multiple mappings (i.e. if an AI agent has to provide a choice)
                # mapping blocks that are common between all provided mappings do NOT get extracted (outside of the agentic node)
                if len(mappings) > 1:
                    # entry gateway
                    self._create_exclusive_gateway(entry_gw_id)

                    # agentic node + its subprocesses
                    self._create_agentic_process(
                        agent_task_id, f"Run {label} - AI Agent", mappings, node_id
                    )

                    # User Feedback (User Task with Camunda 8 form)
                    user_task = ET.SubElement(
                        self.process,
                        self.qn(BPMN2_NS, "userTask"),
                        {"id": feedback_task_id, "name": "User Feedback"},
                    )
                    ext_elements = ET.SubElement(
                        user_task, self.qn(BPMN2_NS, "extensionElements")
                    )
                    ET.SubElement(ext_elements, self.qn(ZEEBE_NS, "userTask"), {})
                    ET.SubElement(
                        ext_elements,
                        self.qn(ZEEBE_NS, "formDefinition"),
                        {"formId": "ai-agent-chat-user-feedback"},
                    )
                    user_io_mapping = ET.SubElement(
                        ext_elements, self.qn(ZEEBE_NS, "ioMapping"), {}
                    )
                    ET.SubElement(
                        user_io_mapping,
                        self.qn(ZEEBE_NS, "input"),
                        {
                            "source": "=agent.responseText",
                            "target": "responseText",
                        },  # evtl = bei source weglassen?
                    )

                    # exit gateway (satisfied?)
                    self._create_exclusive_gateway(
                        satisfaction_gw_id, "User satisfied?"
                    )

                    inserted_nodes.extend(
                        [
                            entry_gw_id,
                            agent_task_id,
                            feedback_task_id,
                            satisfaction_gw_id,
                        ]
                    )

                # remove elif-case if such operator nodes should be ignored
                # elif len(mappings) == 1: # if there is only one mapping, no decision has to be made
                #     for s in mappings[0]:
                #         s_new = s.replace(' ', '_')
                #         s_id = f"Task_{node_id}_{s_new}"
                #         ET.SubElement(
                #             self.process,
                #             self.qn(BPMN2_NS, "task"),
                #             {"id": s_id, "name": s}
                #         )
                #         inserted_nodes.append(s_id)
                print("inserted nodes", inserted_nodes)
        self.inserted_chains[start_node] = tuple(inserted_nodes)

    def _create_chain_placeholder(
        self,
        start_node: str,
        set_vars_script: str | None = None,
        set_vars_name: str = "Set Variables",
    ) -> None:
        """
        Creates the placeholder execution chain (BackendReq -> Poll -> Retrieve -> Common).

        :param set_vars_script: Script of the first task that writes the model to compile,
            defaults to the model with the placeholder values.
        """
        setvars1_id = f"Task_{start_node}_set_vars_1"
        backendreq_id = f"Task_{start_node}_backend_req"
        pollstat_id = f"Task_{start_node}_poll_status"
        retrievecirc_id = f"Task_{start_node}_retrieve_circuit"
        updatevars_id = f"Task_{start_node}_update_vars"
        analyzefailedtransf_id = f"Task_{start_node}_analyze_failed_transf"
        gateway1_id = f"Task_{start_node}_gateway_1"
        gateway2_id = f"Task_{start_node}_gateway_2"
        altend1_id = f"Task_{start_node}_alt_end_1"

        self.update_tasks[start_node] = updatevars_id
        self.fail_transf_tasks[start_node] = analyzefailedtransf_id
        self.alt_ends[start_node].insert(0, altend1_id)
        self.alt_end_event_ids.add(altend1_id)

        # Common parts
        (
            createdeploym_id,
            exejob_id,
            getjobres_id,
            setvars2_id,
            gateway3_id,
            gateway4_id,
        ) = self._create_chain_common(start_node)

        # Specific parts
        self._create_script_task(
            setvars1_id,
            set_vars_name,
            set_vars_script
            or GroovyScript.SCRIPT_SET_VARS_PLACEHOLDER.format(
                jsonModel=self.model_json
            ),
            result_variable="matrix",
        )

        self._create_service_task(
            backendreq_id,
            "Send Backend Request",
            async_after=True,
            exclusive=False,
            method="POST",
            url="http://${ipAdress}:${backendPort}/compile",
            extra_input_maps={
                "headers": {
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                }
            },
            connector_payload_script=GroovyScript.PAYLOAD_BACKEND_REQ_PLACEHOLDER,
            connector_output_parameters=[
                {"name": "uuid", "script": GroovyScript.OUTPUT_UUID_PLACEHOLDER}
            ],
        )

        self._create_service_task(
            pollstat_id,
            "Poll Status",
            async_after=True,
            exclusive=False,
            method="GET",
            url="http://${ipAdress}:${backendPort}/status/${uuid}",
            extra_input_maps={
                "headers": {
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                }
            },
            connector_output_parameters=[
                {
                    "name": "status",
                    "script": GroovyScript.OUTPUT_POLL_STATUS_PLACEHOLDER,
                }
            ],
        )

        self._create_service_task(
            retrievecirc_id,
            "Retrieve Circuit",
            async_after=True,
            exclusive=False,
            method="GET",
            url="http://${ipAdress}:${backendPort}/results/${uuid}",
            extra_input_maps={
                "headers": {
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                }
            },
            connector_output_parameters=[
                {"name": "circuit", "script": GroovyScript.OUTPUT_CIRCUIT_PLACEHOLDER}
            ],
        )

        self._create_exclusive_gateway(
            gateway1_id
        )  # gateway_default_targets is always empty at this stage therefore there will be no default attribute
        self._create_exclusive_gateway(
            gateway2_id
        )  # gateway_default_targets is always empty at this stage therefore there will be no default attribute

        self._create_script_task(
            updatevars_id,
            "Update Variables",
            GroovyScript.SCRIPT_UPDATE_VARS_PLACEHOLDER,
            result_variable="matrix",
        )

        ET.SubElement(
            self.process,
            self.qn(BPMN2_NS, "userTask"),
            {"id": analyzefailedtransf_id, "name": "Analyze Failed Transformation"},
        )

        ET.SubElement(
            self.process, self.qn(BPMN2_NS, "endEvent"), {"id": altend1_id, "name": ""}
        )

        self.inserted_chains[start_node] = (
            setvars1_id,
            backendreq_id,
            gateway1_id,
            pollstat_id,
            gateway2_id,
            retrievecirc_id,
            createdeploym_id,
            exejob_id,
            gateway3_id,
            getjobres_id,
            gateway4_id,
            setvars2_id,
        )

    def _create_chain_clustering(self, start_node: str) -> None:
        """
        Creates a clustering plugin execution chain.
        StartEvent -> Set Variables -> Call Clustering Plugin -> Poll Job Results -> Set Variables -> Analyze Results -> EndEvent
        """
        # Get inputs
        num_clusters_value = self.get_plugin_param_value(start_node, "numberOfClusters")
        num_clusters_expr = self.to_groovy_runtime_or_literal(num_clusters_value)

        entity_points_url_value = self.get_plugin_param_value(
            start_node, "entityPointsUrl"
        )

        relative_residual_value = self.get_plugin_param_value(
            start_node, "relativeResidual"
        )
        relative_residual_expr = self.to_groovy_runtime_or_literal(
            relative_residual_value
        )

        max_iterations_value = self.get_plugin_param_value(start_node, "maxIterations")
        max_iterations_expr = self.to_groovy_runtime_or_literal(
            max_iterations_value, default=200
        )

        tol_value = self.get_plugin_param_value(start_node, "tolerance")
        tol_expr = self.to_groovy_runtime_or_literal(tol_value, default=0.0)

        min_samples_value = self.get_plugin_param_value(start_node, "minSamples")
        min_samples_expr = self.to_groovy_runtime_or_literal(min_samples_value)

        max_epsilon_value = self.get_plugin_param_value(start_node, "maxDistance")
        max_epsilon_expr = self.to_groovy_runtime_or_literal(
            max_epsilon_value, default=-1
        )

        min_cluster_size_value = self.get_plugin_param_value(
            start_node, "minClusterSize"
        )
        min_cluster_size_expr = self.to_groovy_runtime_or_literal(
            min_cluster_size_value
        )

        leaf_size_value = self.get_plugin_param_value(start_node, "leafSize")
        leaf_size_expr = self.to_groovy_runtime_or_literal(leaf_size_value)

        epsilon_value = self.get_plugin_param_value(start_node, "epsilon")
        epsilon_expr = self.to_groovy_runtime_or_literal(epsilon_value)

        min_steepness_value = self.get_plugin_param_value(start_node, "minSteepness")
        min_steepness_expr = self.to_groovy_runtime_or_literal(min_steepness_value)

        node = self.nodes[start_node]

        clustering_alg = self.get_clustering_alg(start_node)
        print(clustering_alg)

        if clustering_alg == "Classical K-Means":
            plugin_url = "http://${ipAdress}:${pluginPort}/plugins/classical-k-means@v0-1-1/process/"
            data_block = (
                "    \"entityPointsUrl=${URLEncoder.encode(uri, 'UTF-8')}\",\n"
                '    "numClusters=${numClusters}",\n'
                '    "maxiter=${maxIter}",\n'
                '    "relativeResidual=${relativeResidual}",\n'
                '    "visualize=true",\n'
            )
        elif clustering_alg == "Classical OPTICS":
            plugin_url = (
                "http://${ipAdress}:${pluginPort}/plugins/optics@v0-1-1/process/"
            )
            algorithm = getattr(node, "algorithmEnum", None)
            method = getattr(node, "methodEnum", None)
            metric = getattr(node, "metricEnum", None)
            data_block = (
                "    \"entityPointsUrl=${URLEncoder.encode(uri, 'UTF-8')}\",\n"
                f'    "methodEnum={method}",\n'
                '    "minSamples=${minSamples}",\n'
                '    "maxEpsilon=${maxEps}",\n'
                '    "epsilon=${epsilon}",\n'
                '    "xi=${minSteepness}",\n'
                '    "minClusterSize=${minClusterSize}",\n'
                f'    "algorithmEnum={algorithm}",\n'
                '    "leafSize=${leafSize}",\n'
                f'    "metricEnum={metric}",\n'
                '    "minkowskiP=2",\n'
                '    "visualize=true",\n'
            )
        elif clustering_alg == "Classical K-Medoids":
            plugin_url = "http://${ipAdress}:${pluginPort}/plugins/classical-k-medoids@v0-1-1/process/"
            initEnum = getattr(node, "initEnum", None)
            algorithm = getattr(node, "algorithmEnum", None)
            data_block = (
                "    \"entityPointsUrl=${URLEncoder.encode(uri, 'UTF-8')}\",\n"
                '    "numClusters=${numClusters}",\n'
                '    "maxiter=${maxIter}",\n'
                f'    "initEnum={initEnum}",\n'
                f'    "methodEnum={algorithm}",\n'
                '    "visualize=true",\n'
            )
        elif clustering_alg == "Quantum K-Means":
            plugin_url = "http://${ipAdress}:${pluginPort}/plugins/quantum-k-means@v0-2-1/process/"
            variant_value = getattr(node, "variant", None)
            data_block = (
                "    \"entityPointsUrl=${URLEncoder.encode(uri, 'UTF-8')}\",\n"
                '    "clustersCnt=${numClusters}",\n'
                f'    "variant={variant_value}",\n'
                '    "tol=${tolerance}",\n'
                '    "maxRuns=${maxIter}",\n'
                '    "backend=aer_statevector_simulator",\n'
                '    "shots=1024",\n'
                '    "ibmqToken=***",\n'
                '    "customBackend=",\n'
                '    "visualize=true",\n'
            )
        else:
            return "this plugin is not supported yet"

        call_plugin_id = f"Task_{start_node}_call_plugin"
        poll_job_id = f"Task_{start_node}_poll_job_res"

        # Get needed parts from common parts
        (
            _,
            _,
            _,
            setvars2_id,
            gateway3_id,
            gateway4_id,
        ) = self._create_chain_common(start_node)

        # Specific parts

        self._create_service_task(
            call_plugin_id,
            name=f"Call {clustering_alg}",
            async_after=True,
            exclusive=False,
            method="POST",
            url=plugin_url,
            extra_input_maps={
                "headers": {
                    "Accept": "application/json",
                    "Content-Type": "application/x-www-form-urlencoded",
                }
            },
            connector_payload_script=GroovyScript.PAYLOAD_CALL_CLUSTERING.format(
                numberOfClustersExpr=num_clusters_expr,
                entityPointsUrl=entity_points_url_value,
                maxIterationsExpr=max_iterations_expr,
                toleranceExpr=tol_expr,
                relativeResidualExpr=relative_residual_expr,
                minSamplesExpr=min_samples_expr,
                maxEpsilonExpr=max_epsilon_expr,
                minClusterSizeExpr=min_cluster_size_expr,
                leafSizeExpr=leaf_size_expr,
                epsilonExpr=epsilon_expr,
                minSteepnessExpr=min_steepness_expr,
                dataBlock=data_block,
            ),
            connector_output_parameters=[
                {"name": "deploymentId", "script": GroovyScript.OUTPUT_CALL_CLUSTERING},
            ],
        )

        self._create_service_task(
            poll_job_id,
            "Poll Job Results",
            async_after=True,
            exclusive=False,
            method="GET",
            url="http://${ipAdress}:${pluginPort}/${deploymentId}",
            extra_input_maps={
                "headers": {
                    "Accept": "application/json",
                    "Content-Type": "application/x-www-form-urlencoded",
                }
            },
            connector_output_parameters=[
                {
                    "name": "resultExecution",
                    "script": GroovyScript.OUTPUT_RESULT_CLUSTERING,
                },
                {"name": "statusJob", "script": GroovyScript.OUTPUT_STATUS_CLUSTERING},
            ],
        )

        self.inserted_chains[start_node] = (
            call_plugin_id,
            gateway3_id,
            poll_job_id,
            gateway4_id,
            setvars2_id,
        )

    def _create_sequence_flow(
        self, fid: str, src: str, tgt: str, process_id: str = None
    ) -> None:
        """Helper to create a single Sequence Flow element."""
        # Resolve IDs
        # src/tgt are bare IDs (e.g. StartEvent_1) or task keys (Task_X)
        if process_id is None:
            parent_process = self.process
        else:
            parent_process = self.process.find(f".//*[@id='{process_id}']")
        src_el_id = src
        tgt_el_id = tgt

        src_el = self.process.find(f".//*[@id='{src_el_id}']")
        tgt_el = self.process.find(f".//*[@id='{tgt_el_id}']")

        if tgt_el is not None:
            if tgt_el.tag != self.qn(BPMN2_NS, "startEvent"):
                ET.SubElement(tgt_el, self.qn(BPMN2_NS, "incoming")).text = fid
                self._fix_incoming_outgoing_order(tgt_el)
        if src_el is not None:
            if src_el.tag != self.qn(BPMN2_NS, "endEvent"):
                ET.SubElement(src_el, self.qn(BPMN2_NS, "outgoing")).text = fid
                self._fix_incoming_outgoing_order(src_el)
        annotation = "yes"
        src_task_id = src.split("_gateway")[0]
        if src_task_id in tgt:
            annotation = "no"
        if "_satisfied" in src:
            sf = ET.SubElement(
                parent_process,
                self.qn(BPMN2_NS, "sequenceFlow"),
                {
                    "id": fid,
                    "sourceRef": src_el_id,
                    "targetRef": tgt_el_id,
                    "name": annotation,
                },
            )
        else:
            sf = ET.SubElement(
                parent_process,
                self.qn(BPMN2_NS, "sequenceFlow"),
                {"id": fid, "sourceRef": src_el_id, "targetRef": tgt_el_id},
            )

        # conditions for agentic loop
        if "_satisfied" in src and "_entry" in tgt:
            cond = ET.SubElement(
                sf,
                self.qn(BPMN2_NS, "conditionExpression"),
                {self.qn(XSI_NS, "type"): "bpmn:tFormalExpression"},
            )
            # Based on 'userSatisfied' key in the feedback form
            cond.text = "=userSatisfied = null or userSatisfied = false"
        # gateway conditions
        elif src.endswith("_gateway_2"):
            cond = ET.SubElement(
                sf,
                self.qn(BPMN2_NS, "conditionExpression"),
                {self.qn(XSI_NS, "type"): "bpmn:tFormalExpression"},
            )
            if tgt.endswith("_retrieve_circuit"):
                cond.text = '${status == "completed"}'
            elif tgt.endswith("_update_vars"):
                cond.text = '${status != "completed" && iterations < 10}'
            elif tgt.endswith("_analyze_failed_transf"):
                cond.text = "${iterations >= 10}"
        elif src.endswith("_gateway_4"):
            cond = ET.SubElement(
                sf,
                self.qn(BPMN2_NS, "conditionExpression"),
                {self.qn(XSI_NS, "type"): "bpmn:tFormalExpression"},
            )
            if tgt.endswith("_analyze_failed_job"):
                cond.text = '${statusJob == "ERROR" || statusJob == "FAILURE"}'
            elif tgt.endswith("_gateway_3"):
                cond.text = '${statusJob != "ERROR" && statusJob != "FINISHED" && statusJob != "FAILURE" && statusJob != "SUCCESS"}'
            elif tgt.endswith("_set_vars_2"):
                cond.text = '${statusJob == "FINISHED" || statusJob == "SUCCESS"}'

    def get_clustering_alg(self, plugin_id: str) -> str:
        """Gets the clustering algorithm type and puts it together into a pretty string"""
        name_map = {
            "Classical k-means": "Classical K-Means",
            "Classical k-medoids": "Classical K-Medoids",
            "Classical optics": "Classical OPTICS",
            "Quantum k-means": "Quantum K-Means",
        }

        node = self.nodes[plugin_id]
        plugin_name = getattr(node, "pluginName", None)
        prefix = plugin_name.split(maxsplit=1)[0]
        suffix = getattr(node, "clusteringAlgorithm", None)
        clustering_alg = prefix + " " + suffix

        return name_map.get(clustering_alg, clustering_alg.replace("-", " ").title())

    def plugin_has_input(self, plugin_id, param_name):
        """
        Checks, if the plugin node contains the specified input parameter
        """
        nodes = self.original_request.get("nodes", [])
        for node in nodes:
            if node.get("id") == plugin_id and node.get("type") == "plugin":
                inputs = node.get("inputs", [])
                return any(
                    isinstance(inp, dict) and inp.get("parameter") == param_name
                    for inp in inputs
                )
        return False

    def extract_placeholder_values(self):
        """Extracts all the values of the int nodes if they are not an int"""
        if not isinstance(self.original_request, dict):
            raise TypeError(
                f"model must be dict, got {type(self.original_request).__name__}"
            )

        nodes = self.original_request.get("nodes", [])
        if not isinstance(nodes, list):
            raise TypeError(f"nodes must be list, got {type(nodes).__name__}")

        placeholders = []
        seen = set()

        for i, node in enumerate(nodes):
            if not isinstance(node, dict):
                raise TypeError(f"nodes[{i}] must be dict, got {type(node).__name__}")
            if node.get("type") == "int" and isinstance(node.get("value"), str):
                key = node["value"].strip()
                # quick fix to determine float
                if "." in key:
                    continue
                if key and key not in seen:
                    seen.add(key)
                    placeholders.append(key)

        return placeholders

    def extract_editable_operators_with_multiple_mappings(self):
        """Extracts all IDs of editable nodes that are operators with multiple possible mappings."""
        if not isinstance(self.original_request, dict):
            raise TypeError(
                f"model must be dict, got {type(self.original_request).__name__}"
            )

        nodes = self.original_request.get("nodes", [])
        if not isinstance(nodes, list):
            raise TypeError(f"nodes must be list, got {type(nodes).__name__}")

        editable_operators = []
        for i, node in enumerate(nodes):
            if not isinstance(node, dict):
                raise TypeError(f"nodes[{i}] must be dict, got {type(node).__name__}")
            if node.get("type") == "editableNode" and not node.get("isDataType", False):
                mappings = node.get("mapping", [])
                if len(mappings) > 1:
                    editable_operators.append(node.get("id"))

        return editable_operators

    def get_plugin_param_value(self, plugin_id: str, param_name: str):
        """Gets the value of a plugin input parameter via edge mapping"""
        nodes = self.original_request.get("nodes", [])
        edges = self.original_request.get("edges", [])

        plugin_node = next(
            (
                node
                for node in nodes
                if node.get("id") == plugin_id and node.get("type") == "plugin"
            ),
            None,
        )
        if not plugin_node:
            return None

        idx = next(
            (
                idx
                for idx, input in enumerate(plugin_node.get("inputs", []))
                if input.get("parameter") == param_name
            ),
            None,
        )
        if idx is None:
            return None

        edge = next(
            (
                edge
                for edge in edges
                if tuple(edge.get("target", (None, None))) == (plugin_id, idx)
            ),
            None,
        )
        if not edge:
            return None

        source_node_id = tuple(edge.get("source", (None, None)))[0]
        source_node = next(
            (node for node in nodes if node.get("id") == source_node_id), None
        )

        return None if source_node is None else source_node.get("value")

    def to_groovy_runtime_or_literal(self, value, default=None):
        # optional: if there is no value
        if value is None:
            value = default

        # still None -> Groovy null
        if value is None:
            return "null"

        # if it is a string (placeholder) -> create process variable
        if isinstance(value, str):
            s = value.strip()
            # treat numeric strings (int/float/scientific) as literals
            try:
                float(s)
                return s
            except ValueError:
                return f'execution.getVariable("{s}")'

        # constant value
        return str(value)

    def _add_zeeb_header(self, body: str):
        prefix = """<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n <bpmn:definitions 
        xmlns:bpmn=\"http://www.omg.org/spec/BPMN/20100524/MODEL\" xmlns:bpmndi=\"http://www.omg.org/spec/BPMN/20100524/DI\" 
        xmlns:dc=\"http://www.omg.org/spec/DD/20100524/DC\" xmlns:zeebe=\"http://camunda.org/schema/zeebe/1.0\" 
        xmlns:di=\"http://www.omg.org/spec/DD/20100524/DI\" xmlns:xsi=\"http://www.w3.org/2001/XMLSchema-instance\" 
        xmlns:modeler=\"http://camunda.org/schema/modeler/1.0\" id=\"Definitions_18jxukq\" targetNamespace=\"http://bpmn.io/schema/bpmn\" 
        exporter=\"Camunda Web Modeler\" exporterVersion=\"f52a7a7\" modeler:executionPlatform=\"Camunda Cloud\" modeler:executionPlatformVersion=\"8.8.0\">\n"""

        suffix = """</bpmn:definitions>"""

        return prefix + body + "\n" + suffix

    def _find_and_remove_common_mapping_blocks(self, mappings: str[[]]):
        """
        Find blocks in mappings of a node that are shared by all mappings,
        i.e. mapping = [[QAOA, QUBO], [VQE, QUBO]] --> QUBO is common block
        """
        # common_mapping_blocks = []
        # filtered_mappings = mappings
        # # only filter if there is more than one mapping
        # if len(mappings) > 1:
        # find common elements among all mappings
        common_set = set(mappings[0]).intersection(*mappings[1:])
        common_mapping_blocks = list(common_set)

        # remove common element
        filtered_mappings = [
            [item for item in sub_list if item not in common_set]
            for sub_list in mappings
        ]

        return common_mapping_blocks, filtered_mappings

    def _create_mapping_subprocess(
        self,
        parent_process,
        node_id: str,
        mapping_blocks: list[str],
        inputs: dict[str, Any],
    ):
        """
        Create subprocess of mapping block(s) inside agentic block
        """
        # unique suffix for each mapping to ensure unique task IDs
        # (problem if multiple mappings share mappings blocks, since node_id and block name remain the same)
        mapping_uuid = uuid.uuid4().hex[:6]
        label = "_".join(mapping_blocks)
        mapping_task_id = f"Task_{node_id}_{mapping_uuid}_{label}"
        mapping_start_id = f"Start_{node_id}_{mapping_uuid}_{label}"
        mapping_end_id = f"End_{node_id}_{mapping_uuid}_{label}"

        ######## chain of elements #########
        sub_process = ET.SubElement(
            parent_process,
            self.qn(BPMN2_NS, "subProcess"),
            {"id": mapping_task_id, "name": "+".join(mapping_blocks)},
        )

        # start event
        ET.SubElement(
            sub_process, self.qn(BPMN2_NS, "startEvent"), {"id": mapping_start_id}
        )
        # end event
        ET.SubElement(
            sub_process, self.qn(BPMN2_NS, "endEvent"), {"id": mapping_end_id}
        )
        chain = [mapping_start_id]
        for block in mapping_blocks:
            block_name = block.replace(" ", "_")
            task_id = f"Service_Task_{node_id}_{mapping_uuid}_{block_name}"
            service_task = ET.SubElement(
                sub_process,
                self.qn(BPMN2_NS, "serviceTask"),
                {"id": task_id, "name": block},
            )
            chain.append(task_id)
            # extesion elmenets
            ext = ET.SubElement(service_task, self.qn(BPMN2_NS, "extensionElements"))
            ET.SubElement(
                ext,
                self.qn(ZEEBE_NS, "taskDefinition"),
                {"type": "io.camunda:http-json:1", "retries": "3"},
            )
            ioMapping = ET.SubElement(ext, self.qn(ZEEBE_NS, "ioMapping"))
            input_sources = [
                "POST",
                f"=http://host.docker.internal:5000/{block.lower()}",  # block or block_name?
                "noAuth",
                inputs,
                "20",
                "20",
            ]
            input_targets = [
                "method",
                "url",
                "authentication.type",
                "body",
                "connectionTimeoutInSeconds",
                "readTimeoutInSeconds",
            ]
            assert len(input_sources) == len(input_targets)
            for src, tgt in zip(input_sources, input_targets):
                ET.SubElement(
                    ioMapping,
                    self.qn(ZEEBE_NS, "input"),
                    {"source": src, "target": tgt},
                )

            task_headers = ET.SubElement(ext, self.qn(ZEEBE_NS, "taskHeaders"))
            task_header_key_values = {
                "resultVariable": "quantumResponse",
                "resultExpression": "={ output: { result: response.body } }",
            }
            for k, v in task_header_key_values.items():
                ET.SubElement(
                    task_headers, self.qn(ZEEBE_NS, "header"), {"key": k, "value": v}
                )
        chain.append(mapping_end_id)
        self.sub_processes[mapping_task_id] = tuple(chain)

        # layout
        positions = self._calculate_subprocess_layout(mapping_task_id)
        self.task_positions_per_node_per_subprocess[mapping_task_id] = positions

        # connect
        flow_map = self._connect_mapping_subprocess_flow(mapping_task_id)
        self.flow_map_per_subprocess[mapping_task_id] = flow_map

    def _connect_mapping_subprocess_flow(self, start_node: str):
        """Creates a sequence flow for agentic chains. Connecting the chains will be separately."""
        chain = self.sub_processes[start_node]

        flow_map = []

        for i in range(len(chain) - 1):
            flow_map.append((self.new_flow(), chain[i], chain[i + 1]))

        # Create Sequence Flows
        for fid, src, tgt in flow_map:
            self._create_sequence_flow(fid, src, tgt, start_node)

        print("agentic flow: main edges connected")

        return flow_map
