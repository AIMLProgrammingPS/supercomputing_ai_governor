"""
The Journal of Supercomputing (Springer Nature)
Track: Simulation-Powered Innovation: Driving the Future of Digital Ecosystems
Description: Compiles and exports publication-grade performance profile charts.
"""

import os
import csv

try:
    import matplotlib.pyplot as plt
except ModuleNotFoundError:
    plt = None

def generate_performance_plots(csv_path: str = "logs/telemetry.csv", output_png: str = "logs/performance_chart.png"):
    if plt is None:
        print("[Visualizer Error] matplotlib is required to generate plots. Install it with: python3 -m pip install matplotlib")
        return False

    if not os.path.exists(csv_path):
        print(f"[Visualizer Error] Cannot trace data. Target {csv_path} does not exist.")
        return False

    cycles, cpu_loads, tasks = [], [], []
    scales, efficiency_saved = [], []
    workload_iterations, graph_nodes = [], []
    
    with open(csv_path, mode="r") as f:
        reader = csv.DictReader(f)
        for row in reader:
            cycles.append(int(row["Cycle"]))
            cpu_loads.append(float(row["CPULoad"]))
            tasks.append(int(row["PendingTasks"]))
            scales.append(float(row.get("Scale", 1.0)))
            efficiency_saved.append(float(row.get("EfficiencySaved", 0.0)) * 100.0)
            workload_iterations.append(int(row.get("WorkloadIterations", 0)))
            graph_nodes.append(int(row.get("GraphNodes", 0)))

    has_governed_workload = any(workload_iterations) or any(graph_nodes) or any(efficiency_saved)

    if has_governed_workload:
        fig, axes = plt.subplots(3, 1, figsize=(10, 9), sharex=True)
        ax1, ax3, ax4 = axes
    else:
        fig, ax1 = plt.subplots(figsize=(9, 5))
        ax3 = None
        ax4 = None

    color = '#d62728'
    ax1.set_ylabel('CPU Utilization (%)', color=color, fontweight='bold')
    ax1.plot(cycles, cpu_loads, color=color, marker='o', linewidth=2, label="Measured CPU Load")
    ax1.tick_params(axis='y', labelcolor=color)
    ax1.grid(True, linestyle='--', alpha=0.5)

    ax2 = ax1.twinx()  
    color = '#1f77b4'
    ax2.set_ylabel('Pending Scheduler Queue Tasks', color=color, fontweight='bold')
    ax2.bar(cycles, tasks, color=color, alpha=0.25, width=0.4, label="Queue Load Balance")
    ax2.tick_params(axis='y', labelcolor=color)
    ax1.set_title('Telemetry Signal Conditioning', fontsize=11, fontweight='bold')

    if has_governed_workload:
        ax3.set_ylabel('Policy Scale', fontweight='bold')
        ax3.plot(cycles, scales, color='#2ca02c', linewidth=2, label="Workload Fidelity Scale")
        ax3.set_ylim(0.0, 1.05)
        ax3.grid(True, linestyle='--', alpha=0.5)

        ax3b = ax3.twinx()
        ax3b.set_ylabel('Saved Load (%)', color='#9467bd', fontweight='bold')
        ax3b.plot(cycles, efficiency_saved, color='#9467bd', linewidth=2, label="Efficiency Saved")
        ax3b.tick_params(axis='y', labelcolor='#9467bd')
        ax3.set_title('Robust LP Mitigation Response', fontsize=11, fontweight='bold')

        ax4.set_xlabel('Simulation Execution Cycle', fontweight='bold')
        ax4.set_ylabel('Monte Carlo Iterations', color='#ff7f0e', fontweight='bold')
        ax4.plot(cycles, workload_iterations, color='#ff7f0e', linewidth=2, label="Monte Carlo Iterations")
        ax4.tick_params(axis='y', labelcolor='#ff7f0e')
        ax4.grid(True, linestyle='--', alpha=0.5)

        ax4b = ax4.twinx()
        ax4b.set_ylabel('Graph Nodes', color='#17becf', fontweight='bold')
        ax4b.plot(cycles, graph_nodes, color='#17becf', linewidth=2, label="PageRank Graph Nodes")
        ax4b.tick_params(axis='y', labelcolor='#17becf')
        ax4.set_title('Governed Workload Resolution', fontsize=11, fontweight='bold')
    else:
        ax1.set_xlabel('Simulation Execution Cycle', fontweight='bold')

    fig.suptitle('Ecosystem Governance Metrics (Simulation-Powered Innovation)', fontsize=12, fontweight='bold')
    fig.tight_layout()
    
    os.makedirs(os.path.dirname(output_png) or '.', exist_ok=True)
    plt.savefig(output_png, dpi=300)
    plt.close()
    print(f"[Visualizer Success] Publication chart created successfully at: {output_png}")
    return True

if __name__ == "__main__":
    generate_performance_plots()
