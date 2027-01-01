Optimization Loop
=================

QAOA and VQE have parameters that need to be optimized.
For the targets ``qasm``, ``qiskit`` and ``braket``, the backend only returns the circuit with the given parameters.
For the target ``workflow``, the generated workflow also optimizes them:

1. Compile and run the circuit with the current parameters.
2. Calculate the cost from the measured counts.
3. Let the optimizer choose the next parameters.
4. Repeat until the optimizer converged or the maximum number of iterations is reached.

The maximum number of iterations can be set in the node (``maxIterations``) and changed in the start form of the workflow.
The available optimizers are ``COBYLA``, ``SPSA`` and ``NELDER_MEAD``.

.. list-table::
    :header-rows: 1
    :widths: 30 35 35

    * -
      - QAOA
      - VQE
    * - Problems
      - MaxCut, Max2SAT, GraphColoring, QUBO
      - Same as QAOA, Hamiltonian
    * - Default maximum of iterations
      - 10 per parameter, at least 100
      - Same as QAOA
    * - Default start values
      - gamma 0.5, beta 0.2
      - 0.5 for all angles
    * - Connected blocks
      - Part of every iteration
      - Run once with the best angles

Graph problems
--------------

QAOA and VQE solve these problems with one qubit per node or variable.
The input is a list of pairs, for example ``[[0,1],[1,2]]``.

- **MaxCut**: Split the nodes into two groups so that as many edges as possible connect both groups.
- **GraphColoring**: Color the nodes with two colors so that as few edges as possible connect nodes of the same color.
- **Max2SAT**: Each pair is a clause of two variables. Satisfy as many clauses as possible.

Variables of Max2SAT count from 1, and a negative number negates the variable, for example ``[[1,-2],[2,3]]``.
If the list contains a 0, the variables count from 0 and cannot be negated.

The workflow returns the best solution measured in all iterations.

QUBO
----

A QUBO is given by a square matrix ``Q`` in the field ``qubo``, for example ``[[-1, 2], [0, -1]]``.
QAOA and VQE search for the values 0 or 1 of the variables ``x`` with the smallest ``x^T Q x``,
or with the largest one if ``goal`` is ``maximize``.

- Qubit ``i`` is variable ``i``. Variables without couplings get a qubit too.
- The coupling of two variables is ``Q[i][j] + Q[j][i]``, so the matrix does not have to be symmetric or triangular.
- The matrix needs at least two variables and one coupling.

The workflow returns the best solution measured in all iterations and its value ``x^T Q x``.

QAOA divides the matrix by a number, so that the largest coefficient of its Ising form is 1/2, as for MaxCut.
Without this, large entries make the optimization of ``gamma`` much harder.
``gamma`` refers to the scaled matrix. The returned value is calculated with the original matrix.

.. _qubo-node:

Automatic algorithm selection
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

With the node type ``qubo``, the backend selects the algorithm and the number of layers:

.. code-block:: json

    {
      "id": "solver",
      "type": "qubo",
      "qubo": "[[-1, 2], [0, -1]]",
      "goal": "minimize",
      "algorithms": ["QAOA", "VQE"],
      "runOn": "simulator",
      "optimizer": "COBYLA",
      "maxIterations": null,
      "outputIdentifier": "qubo_reg"
    }

- ``algorithms``: Only these algorithms can be selected. Without this field, all of them are possible.
- ``runOn``: For ``quantum_computer``, the NISQ Analyzer removes circuits with a too high error chance.
  This can take minutes. For ``simulator``, it is not used.

The backend replaces the node by a QAOA or VQE node before it processes the model.
VQE uses the ansatz ``HardwareEfficient``.
A workflow only contains the new node, so the algorithm stays the same in all iterations.

The rules of the selection are described in :ref:`qubo-algorithm-selection`.

QAOA
----

The circuit starts with a Hadamard gate on every qubit.
Each of the ``p`` layers then applies the cost gates of the problem with ``gamma`` and Rx gates with ``beta``.

``gamma`` and ``beta`` are comma-separated lists with one value per layer, so ``2 * p`` parameters are optimized.
If there are fewer values than layers, the last value is repeated.

Blocks connected to the output of QAOA are part of the optimized circuit and run in every iteration.

VQE
---

Hamiltonian
~~~~~~~~~~~

A Hamiltonian is a sum of weighted Pauli terms, for example ``0.5*X0X1 - 1.0*Z0 + 0.3``.
The number after ``X``, ``Y`` or ``Z`` is the index of the qubit, starting at 0.
VQE searches for the state with the lowest energy.

Terms that need different measurement bases are measured with separate circuits.
One iteration can therefore run several circuits.
After the optimization, the best angles are measured once more, and this energy is returned.
This measurement counts as an iteration.

Ansatz
~~~~~~

Both types start with a layer of rotations.
Each further layer consists of a chain of CNOT gates followed by rotations.

.. list-table::
    :header-rows: 1
    :widths: 25 30 45

    * - Ansatz
      - Rotations
      - Number of angles
    * - ``HardwareEfficient``
      - Ry
      - ``qubits * (layers + 1)``
    * - ``RyRz``
      - Ry, then Rz
      - ``2 * qubits * (layers + 1)``

The angles are given layer by layer.
For ``RyRz``, each layer starts with the Ry angles of all qubits, followed by the Rz angles of all qubits.

Use ``RyRz`` if a term contains an odd number of ``Y``, such as ``Y0`` or ``X0Y1``.
The energy of these terms is always 0 with ``HardwareEfficient``.

Connected blocks
----------------

Blocks connected to the output of QAOA or VQE need a measurement.
They cannot contain another VQE or QAOA.
