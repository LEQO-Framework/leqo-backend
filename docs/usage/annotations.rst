Annotations
===========

Qubit Classification
--------------------
This section provides definitions of key terms to ensure consistent usage throughout the document.

.. glossary::

node
    The smallest model element in LEQO, representing a logical operation with defined inputs and outputs; each node has an associated snippet that implements its behavior.

snippet
    An OpenQASM code fragment that serves as a concrete implementation attached to a node, defining quantum operations on specified qubits.

backend
    The LEQO component responsible for compiling, optimizing, and executing snippets, transforming high-level models into executable quantum instructions.

In LEQO’s OpenQASM snippet-based design, a set of semantic labels is introduced to characterize
how qubits are utilized and managed, enabling more effective reasoning about the qubit lifecycle
and the data flow between snippets.

.. _definition_table:

.. list-table:: Ingoing Qubits
   :widths: 20 80
   :header-rows: 1

   * - Name
     - Description
   * - Linking Qubit
     - A qubit annotated with ``@leqo.input``.
       These qubits serve as the entry points for quantum states passed between snippets
       and may be in arbitrary or entangled states.
   * - Clean Ancilla
     - A qubit declared in the current snippet without any annotation, that has already been initialized to ``|0⟩`` outside the snippet.
       It can serve as clean temporary workspace
       or be used to introduce a working qubit intended to pass information to other snippets as a Linking Qubit.
   * - Dirty Ancilla
     - A qubit used for temporary computation that may be entangled or hold an unknown state.
       Declared with ``@leqo.dirty``, it must not be measured
       and must be restored to its original state before the snippet ends.

.. list-table:: Outgoing Qubits
   :widths: 20 80
   :header-rows: 1

   * - Name
     - Description
   * - Linking Qubit
     - A qubit annotated with ``@leqo.output`` .
       These qubits serve as the exit points for quantum states passed between snippets
       and may be in arbitrary or entangled states.
   * - Reusable Ancilla
     - A qubit explicitly reset to ``|0⟩`` within a snippet and annotated with ``@leqo.reusable``.
       Reusable ancillae are considered clean ancillae in future snippets.
   * - Uncomputable Ancilla
     - A qubit annotated with ``@leqo.reusable`` within a ``@leqo.uncompute`` block.
       These qubits are only uncomputed and returned to clean ancillae when the backend determines it is beneficial,
       allowing the code as a whole to be optimised.
   * - Entangled Ancilla
     - A qubit that is neither annotated with ``@leqo.output`` nor with ``@leqo.reusable`` within the snippet.
       It may be in a non-zero or entangled state and cannot safely be reused without restrictions.
       Entangled ancillae are considered dirty ancillae in future snippets.

Annotation Usage Overview
-------------------------
A developer can create mappings between a concrete implementation (openqasm) and a program modeled in the `frontend <https://github.com/LEQO-Framework/low-code-modeler>`_ by using various openqasm3 annotations.

Annotations can be emulated in openqasm2 by using special comments.

.. warning::
    The `whole line <https://openqasm.com/language/directives.html#annotations#:~:text=continue%20to%20the%20end%20of%20the%20line>`_ will be interpreted like an annotation.
    Therefore you cannot use inline-comments on annotations!




Generated Encode-Value Snippets
-------------------------------

Some backend enrichments generate OpenQASM snippets from classical values.
Amplitude encoding and matrix encoding are examples of this case.
The amplitude encoding handler accepts a constant classical array, generates a quantum state-preparation circuit from this array, and exposes the generated quantum register as an output of the snippet.
The matrix encoding handler follows the pattern `Matrix Encoding <https://doi.org/10.1049/qtc2.12032>`_: it accepts a constant flat array, interprets it as a square matrix ``A`` with ``2^n`` rows and represents it as the operation ``U = e^(-iHt)``.
If ``A`` is Hermitian, ``H`` is ``A``. Otherwise ``H`` is the Hermitian matrix ``[[0, A], [A†, 0]]``, which needs one more qubit (the last one of the register).
The field ``time`` sets ``t`` (default: 1).
The operation is applied to the register at input 1. Without this input, it is applied to new qubits in the state ``|0⟩``.

In these cases, the classical array is not represented as an ``@leqo.input`` qubit register.
Instead, it is used by the backend during snippet generation.
The generated quantum register is marked with ``@leqo.output`` so that the prepared or transformed state can be passed to following nodes in the model.

The encode-value handlers follow the existing annotation model by exposing the generated register as a linking output.
They do not introduce a separate ancilla-management mechanism or new uncomputation logic.

.. list-table:: Encode-value handlers and generated outputs
    :header-rows: 1
    :widths: 25 35 40

    * - Handler
      - Classical input
      - Generated quantum output
    * - Amplitude encoding
      - Constant array interpreted as an amplitude vector
      - State-preparation circuit generated with qclib `BaaLowRankInitialize` within the error bound `maxError` and exposed as `@leqo.output`
    * - Schmidt encoding
      - Constant array interpreted as a state vector
      - State-preparation circuit generated from the Schmidt decomposition within the error bound `maxError` and exposed as `@leqo.output`
    * - Matrix encoding
      - Constant flat array interpreted as a square matrix, and optionally a quantum register at input 1
      - Operation ``e^(-iHt)`` generated with Qiskit `UnitaryGate`, its register is exposed as `@leqo.output`

Generated Encoding and State Preparation Snippets
-------------------------------------------------
In addition to the encode-value handlers, the backend generates specific OpenQASM snippets for other data encodings and quantum state preparations. These also typically expose the resulting quantum registers as linking outputs.

.. list-table:: Encoding and State Preparation Handlers
    :header-rows: 1
    :widths: 20 30 50

    * - Handler
      - Classical/Quantum Input
      - Generated Behavior
    * - Angle Encoding
      - Classical scalar or array
      - Normalizes values and applies rotation gates (e.g., ``Ry(2θ)``) to encode classical data into quantum amplitudes. The register is exposed via ``@leqo.output``.
    * - Basis Encoding
      - Classical integer, float or array
      - Maps classical values to the computational basis using Pauli-X gates in Little-Endian format. Floats are rounded to as many binary places as needed to stay within ``maxError``, or to keep the decimal places of the input if it is not set. Generates metadata annotations like ``@leqo.twos_complement`` for fixed-point precision.
    * - W-State
      - Register size (integer)
      - Deterministically generates a polynomial-depth quantum circuit to prepare a W-state across the requested number of qubits.

Generated Algorithmic and Structural Snippets
---------------------------------------------
The backend dynamically synthesizes complex algorithmic building blocks and control-flow structures based on user configurations and input constraints.

.. list-table:: Algorithmic and Structural Handlers
    :header-rows: 1
    :widths: 20 30 50

    * - Handler
      - Input Constraints
      - Generated Behavior
    * - Deutsch-Jozsa (DJ)
      - Binary mask or oracle type
      - Synthesizes a complete constant or balanced multi-qubit oracle circuit dynamically.
    * - Universal Oracle
      - Array of marked states
      - Generates a phase-flip oracle corresponding to the explicitly provided marked states.
    * - Grover Diffuser
      - Quantum register
      - Generates the amplitude amplification (inversion about the mean) operator across the target register.
    * - QAOA
      - Graph topology, parameters
      - Generates cost and mixer Hamiltonians based on the classical graph structure. Resolves parameter array padding automatically.
    * - VQE
      - Layers, parameters, Hamiltonian or graph problem
      - Generates a parameterized hardware-efficient ansatz. The parameters are optimized in workflows, see :doc:`Optimization Loop <optimization-loop>`.
    * - MCMT
      - Control count, target register
      - Applies native OpenQASM 3 control modifiers (e.g., ``ctrl @``) and unrolls target arrays for multi-controlled multi-target operations.
    * - If / Else
      - Classical boolean expression
      - Maps a nested visual subgraph directly into native OpenQASM 3 ``if`` and ``else`` conditional branching statements.
    * - Repeat
      - Iteration count (integer)
      - Statically unrolls the contained subgraph for the specified number of iterations, successfully isolating generated identifiers to prevent variable collisions.

.. _input-anker:

Input
-----

Input qubits, also referred to as linking qubits, act as entry points for quantum states transferred between snippets (see :ref:`Linking Qubit definition <definition_table>`).
They may exist in arbitrary states, including entangled configurations.

One input is defined as a single qubit register (:class:`~openqasm3.ast.QubitDeclaration`) with a single ``@leqo.input`` annotation.
The annotation specifies the index of the corresponding input.

* Inputs can be of arbitrary size (See :ref:`input-memory-layout`)
* Inputs have to be defined as contiguous memory
    One :class:`~openqasm3.ast.QubitDeclaration` corresponds to one input
* Input indices must be selected from a contiguous range of integers starting at `0`
   No skips, no duplicates
* Inputs may be declared anywhere in code
* Input annotations may only appear on a :class:`~openqasm3.ast.QubitDeclaration`
* Input annotations may only appear once per statement

.. code-block:: openqasm3
    :linenos:

    // Qubit array
    @leqo.input <<InputIndex>>
    qubit[<<length>>] someName;

.. code-block:: openqasm3
    :linenos:

    // Single qubit
    @leqo.input <<InputIndex>>
    qubit someName;

``<<InputIndex>>`` is replaced with the index of an input (positive integer literal)

.. code-block:: openqasm3
    :linenos:

    // Example
    @leqo.input 0
    qubit someName;

.. warning::
    `input` cannot be used as an identifier as it is a keyword in OpenQASM3.

OpenQASM 2
~~~~~~~~~~

Input annotations in OpenQASM 2 are expressed using comment syntax:

.. code-block:: openqasm2
    :linenos:

    // @leqo.input 0
    qreg someName;

    // @leqo.input 1
    qreg someOtherName[3];

.. note::
    All constraints mentioned above for OpenQASM 3 also apply here

.. _input-memory-layout:

Memory Layout
~~~~~~~~~~~~~

There is no explicit limit to the size (qubit count) of an input.
However, the number of physical qubits on a real device is limited.
See :ref:`reusable-qubit-annotation` for workarounds.

The annotated input size must match the input size of the corresponding node from the `visual model <https://github.com/LEQO-Framework/low-code-modeler>`_.
Inputs are expected to be **Little Endian**.

The backend actively ensures that input qubits are initialized.
All other qubits can be assumed to be ``|0⟩``.

.. note::
    The `specification <https://openqasm.com/language/types.html#qubits#:~:text=Qubits%20are%20initially%20in%20an%20undefined%20state>`_ allows implementors of openqasm3 to initialize qubits to an undefined state.
    However, in practice major implementations (e.g. IBM) initialize qubits to ``|0⟩``.

In the future, it is planned to allow to input less qubits than specified using the annotation.
In this case the backend would fill the lowest bytes with the actual input and ensure the upper bytes are initialized to zero:

    .. csv-table:: Example input register of size `7`
        :header: "0", "1", "2", "3", "4", "5", "6"

        "p[0]", "p[1]", "p[2]", "p[3]", "p[4]", "p[5]", "p[6]"
        "p[0]", "p[1]", "\|0⟩", "\|0⟩", "\|0⟩", "\|0⟩", "\|0⟩"

Output
------

Output qubits, also referred to as linking qubits, act as exit points for quantum states transferred between snippets (see :ref:`Linking Qubit definition <definition_table>`).
They may exist in arbitrary states, including entangled configurations.

One output is defined as a single alias (:class:`~openqasm3.ast.AliasStatement`) with a single ``@leqo.output`` annotation.
The annotation specifies the index of the corresponding output.

* One qubit may only be used in one output at most
* Outputs may be concatenated from multiple non-contiguous blocks of memory.
* Output indices must be selected from a contiguous range of integers starting at `0`
    No skips, no duplicates
* Outputs may be declared anywhere in code
* Outputs may be used like any other alias
* Output annotations may only appear above a :class:`~openqasm3.ast.AliasStatement` pointing to qubits
* Output annotations may only appear once per statement

.. code-block:: openqasm3
    :linenos:

    @leqo.output <<OutputIndex>>
    let someOutput = <<Expression>>;

``<<OutputIndex>>`` is replaced with the index of an output (positive integer literal)

.. code-block:: openqasm3
    :linenos:

    // Example
    qubit[10] a;
    qubit[4] b;

    @leqo.output 0
    let output1 = a[1:2:3] ++ b[{1,2,3}];

.. note::
    Even if the ouput alias is not used in code, an alias must be defined to mark qubits as linking qubits.
    The identifier is insignificant.

.. warning::
    `output` cannot be used as an identifier as it is a keyword in OpenQASM3.

OpenQASM 2
~~~~~~~~~~

OpenQASM 2 does not support aliases.
As a result, output annotations must include both the annotation and alias in comments:

.. code-block:: openqasm2
    :linenos:

    qreg a[4];
    qreg b[3];

    // @leqo.output 0
    // let outputQubits = a[0:2] ++ b[{1, 2}];

.. note::
    All constraints mentioned above for OpenQASM 3 also apply here

.. _reusable-qubit-annotation:

Reusable Ancillae
-----------------

If the programmer manually resets a qubit they can mark it as reusable.
To do so, one can declare an alias to the reusable qubits.

* Reusable ancillae may not be marked as output
* Reusable annotated aliases may be declared anywhere in code
* Reusable annotated aliases may be used like any other alias
* Reusable annotations may only appear above a :class:`~openqasm3.ast.AliasStatement` pointing to qubits
* Reusable annotations may only appear once per statement
* Reusable annotations mark qubits that are no longer entangled and reset to ``|0⟩``

    This actions has to be manually implemented by the user and guarantees that the backend is free to reuse the qubit

.. code-block:: openqasm3
    :linenos:

    @leqo.reusable
    let reusable1 = <<Expression>>;

.. code-block:: openqasm3
    :linenos:

    // Example
    @leqo.reusable
    let reusable1 = a[0];

.. note::
    Even if the reusable alias is not used in code, an alias must be defined to mark qubits as reusable.
    The identifier is insignificant.

OpenQASM 2
~~~~~~~~~~

As with outputs, reusable annotations must be fully written as comments:

.. code-block:: openqasm2
    :linenos:

    // @leqo.reusable
    // let ancillaOut = a[0];

.. note::
    All constraints mentioned above for OpenQASM 3 also apply here

Entangled & Dirty Ancillae
--------------------------
If qubits are used within a snippet and are not annotated with either ``@leqo.output`` or ``@leqo.reusable``,
they are classified as entangled ancillae.
When those same qubits are explicitly used **as input qubits** in later snippets, they are regarded as dirty ancillae.
Dirty ancillae may exist in an arbitrary quantum state, potentially entangled with other qubits,
and must be explicitly annotated with ``@leqo.dirty`` to signify their intentional reuse as inputs in a snippet.

To use dirty ancillae within a snippet, the programmer must explicitly opt in by annotating the qubit declaration with ``@leqo.dirty``.

* The ``@leqo.dirty`` annotation follows the same implementation rules as input definitions, but omits indexing, as defined in :ref:`input definition <input-anker>`

.. warning::
    The state of a dirty ancilla qubit can be altered temporarily but must be restored at the end of a snippet.
    Therefore measuring or uncompute operations on a dirty qubit are not permitted.

.. code-block:: openqasm3
    :linenos:

    // Single dirty ancilla
    @leqo.dirty
    qubit singleDirtyAncilla;

.. code-block:: openqasm3
    :linenos:

    // Dirty ancilla array
    @leqo.dirty
    qubit[<<length>>] dirtyAncillaArray;

OpenQASM 2
~~~~~~~~~~

Dirty qubits in OpenQASM 2 follow the same pattern with standalone comments:

.. code-block:: openqasm2
    :linenos:

    // @leqo.dirty
    qreg dirtyTemp[2];

.. note::
    All constraints mentioned above for OpenQASM 3 also apply here

Uncomputation
-------------
When modified clean ancillae or linking qubits can be uncomputed, the programmer may provide an explicit uncomputation block to allow for safe reuse of those qubits.
This is done using the ``@leqo.uncompute`` annotation, which defines a scoped region that is disabled by default via an ``if (false)`` statement.
The compiler may override this statement to ``true`` if uncomputation of the associated qubits is determined to be necessary.

A qubit annotated with ``@leqo.reusable`` within such a block is referred to as an uncomputable ancilla.

* The ``@leqo.uncompute`` annotation must appear directly above an ``if (false)`` statement with a block body that must not be followed by an ``else`` statement
* ``@leqo.uncompute`` annotations may appear multiple times in a program, each time referring to different uncomputation logic
* Nested ``@leqo.uncompute`` if-blocks are not allowed
* A ``@leqo.uncompute`` if-block must be declared at global scope
* All ``@leqo.uncompute`` blocks together must reverse all transformations on the associated qubit, removing entanglement and restoring each to the ``|0⟩`` state
* ``@leqo.uncompute`` blocks only operate on existing variables, qubits or selfdeclared aliases
* A ``@leqo.uncompute`` if-block must declare the uncomputed ancillae as reusable qubits by using the corresponding ``@leqo.reusable`` annotation

.. warning::
    Qubits previously annotated with ``@leqo.dirty`` must not be uncomputed.
    This constraint is not enforced by the backend; it is the user's responsibility to ensure compliance.
    Violating this rule may lead to undefined behavior or incorrect program semantics.


.. code-block:: openqasm3
    :linenos:

    @leqo.uncompute
    if (false) {
        h reusable1; // some uncompute operation

        @leqo.reusable
        let reusable1 = dirtyAncilla1;
    }

OpenQASM 2
~~~~~~~~~~
An uncompute block is marked explicitly, as shown below:

.. code-block:: openqasm2
    :linenos:

    // @leqo.uncompute start
    h reusable1; // some uncompute operation
    
    // @leqo.reusable
    // let reusable1 = dirtyAncilla1;
    // @leqo.uncompute end

.. note::
    A uncompute block must start with ``// @leqo.uncompute start`` and end with ``// @leqo.uncompute end``
