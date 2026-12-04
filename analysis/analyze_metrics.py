import json
import math
import os
import statistics
import matplotlib.pyplot as plt
import pandas as pd
import re
import shutil

RAW_DATA_DIR = 'data/raw'
PROCESSED_DIR = 'data/processed'
PROCESSED_RUNS_DIR = os.path.join(PROCESSED_DIR, 'runs')
PROCESSED_AGGREGATES_DIR = os.path.join(PROCESSED_DIR, 'aggregates')
PROCESSED_COMPARISONS_DIR = os.path.join(PROCESSED_DIR, 'comparisons')
REQUEST_RESULTS_FILE = 'request-results.json'
RESOURCE_USAGE_FILE = 'resource-usage.json'
SUMMARY_FILE = 'summary.json'
GLOBAL_SUMMARY_FILE = 'global_summary.json'
GLOBAL_REPORT_FILE = 'protocol-comparison-report.md'
COMPARISON_METRICS = {
	'avgLatencyMs': {
		'title': 'Latência Média',
		'ylabel': 'Latência (ms)',
		'filename': 'avg-latency-protocols.png',
		'color': 'orange'
	},
	'p50LatencyMs': {
		'title': 'P50 Latência',
		'ylabel': 'Latência (ms)',
		'filename': 'p50-latency-protocols.png',
		'color': 'green'
	},
	'p95LatencyMs': {
		'title': 'P95 Latência',
		'ylabel': 'Latência (ms)',
		'filename': 'p95-latency-protocols.png',
		'color': 'blue'
	},
	'p99LatencyMs': {
		'title': 'P99 Latência',
		'ylabel': 'Latência (ms)',
		'filename': 'p99-latency-protocols.png',
		'color': 'purple'
	},
	'avgThroughputReqPerSec': {
		'title': 'Throughput Médio',
		'ylabel': 'Requisições por segundo',
		'filename': 'throughput-protocols.png',
		'color': 'purple'
	},
	'avgCpuPercent': {
		'title': 'Uso Médio de CPU',
		'ylabel': 'CPU (%)',
		'filename': 'cpu-protocols.png',
		'color': 'blue'
	},
	'avgMemoryMB': {
		'title': 'Uso Médio de Memória',
		'ylabel': 'Memória (MB)',
		'filename': 'memory-protocols.png',
		'color': 'green'
	}
}

os.makedirs(PROCESSED_RUNS_DIR, exist_ok=True)
os.makedirs(PROCESSED_AGGREGATES_DIR, exist_ok=True)
os.makedirs(PROCESSED_COMPARISONS_DIR, exist_ok=True)


def scenario_sort_key(scenario):
	match = re.match(
		r'(\d+)req-(\d+)kb-(\d+)conc',
		scenario
	)

	if not match:
		return (0, 0, 0)

	requests = int(match.group(1))
	payload = int(match.group(2))
	concurrency = int(match.group(3))

	return (
		requests,
		payload,
		concurrency
	)

def load_json(path):
	with open(path, 'r') as f:
		return json.load(f)


def save_json(path, data):
	with open(path, 'w') as f:
		json.dump(data, f, indent=2)


def load_all_global_summaries():
	summaries = {}

	scenarios = sorted(
		os.listdir(PROCESSED_AGGREGATES_DIR),
		key=scenario_sort_key
	)

	for scenario in scenarios:
		summary_path = os.path.join(
			PROCESSED_AGGREGATES_DIR,
			scenario,
			GLOBAL_SUMMARY_FILE
		)

		if not os.path.exists(summary_path):
			continue

		summaries[scenario] = load_json(
			summary_path
		)

	return summaries


def build_comparison_summary():
	summaries = load_all_global_summaries()

	return summaries


def load_all_run_summaries():
	summaries = {}

	scenarios = sorted(
		os.listdir(PROCESSED_AGGREGATES_DIR),
		key=scenario_sort_key
	)

	for scenario in scenarios:
		summary_path = os.path.join(
			PROCESSED_AGGREGATES_DIR,
			scenario,
			SUMMARY_FILE
		)

		if not os.path.exists(summary_path):
			continue

		summaries[scenario] = load_json(
			summary_path
		)

	return summaries


def save_comparison_summary(comparison_summary):
	save_json(
		os.path.join(
			PROCESSED_COMPARISONS_DIR,
			f'comparison-{SUMMARY_FILE}'
		),
		comparison_summary
	)


T_CRITICAL_95 = [
	None, 12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306,
	2.262, 2.228, 2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110,
	2.101, 2.093, 2.086, 2.080, 2.074, 2.069, 2.064, 2.060, 2.056,
	2.052, 2.048, 2.045, 2.042
]


def summarize_runs(values):
	mean = statistics.mean(values)
	stdev = statistics.stdev(values) if len(values) > 1 else 0
	ci95 = None
	if len(values) > 1:
		degrees_of_freedom = len(values) - 1
		t_critical = T_CRITICAL_95[degrees_of_freedom] \
			if degrees_of_freedom < len(T_CRITICAL_95) else 1.96
		margin = t_critical * stdev / (len(values) ** 0.5)
		ci95 = {
			'lower': round(mean - margin, 2),
			'upper': round(mean + margin, 2),
			'margin': round(margin, 2)
		}
	return {
		'mean': round(mean, 2),
		'min': round(min(values), 2),
		'max': round(max(values), 2),
		'stdev': round(stdev, 2),
		'n': len(values),
		'ci95': ci95
	}


def time_weighted_resource_mean(usage, metric_name):
	weighted_total = 0.0
	total_weight = 0.0
	has_interval_metadata = False
	for sample in usage:
		weight = sample.get('intervalSincePreviousMs')
		value = sample.get(metric_name)
		if weight is not None:
			has_interval_metadata = True
		if weight is None or value is None:
			continue
		try:
			weight = float(weight)
			value = float(value)
		except (TypeError, ValueError):
			continue
		if not math.isfinite(weight) or not math.isfinite(value) or weight <= 0:
			continue
		weighted_total += value * weight
		total_weight += weight

	if total_weight > 0:
		return weighted_total / total_weight, total_weight
	if has_interval_metadata:
		return None, 0.0

	# Backward compatibility for resource files without interval metadata.
	values = [
		float(sample[metric_name])
		for sample in usage
		if sample.get(metric_name) is not None
		]
	return (statistics.mean(values), 0.0) if values else (None, 0.0)


def clip_resource_samples_to_run(request_data, usage):
	start_time = request_data.get('startTime')
	end_time = request_data.get('endTime')
	if start_time is None or end_time is None:
		return usage

	try:
		start_time = float(start_time)
		end_time = float(end_time)
	except (TypeError, ValueError):
		return usage

	clipped = []
	for sample in usage:
		timestamp = sample.get('timestamp')
		interval = sample.get('intervalSincePreviousMs')
		if timestamp is None:
			clipped.append(sample)
			continue
		try:
			timestamp = float(timestamp)
			interval = float(interval) if interval is not None else None
		except (TypeError, ValueError):
			continue

		if interval is None:
			if start_time <= timestamp <= end_time:
				point = dict(sample)
				point['elapsedMs'] = timestamp - start_time
				clipped.append(point)
			continue
		if not math.isfinite(timestamp) or not math.isfinite(interval) or interval <= 0:
			continue

		interval_start = timestamp - interval
		# Keep only complete Docker sampling intervals inside the measured run.
		# Partial boundary intervals may include idle time before/after the load.
		if interval_start < start_time or timestamp > end_time:
			continue

		point = dict(sample)
		point['timestamp'] = timestamp
		point['elapsedMs'] = point['timestamp'] - start_time
		clipped.append(point)

	return clipped


def calculate_summary(request_data, usage):
	resource_intervals = [
		e['intervalSincePreviousMs']
		for e in usage
		if e.get('intervalSincePreviousMs') is not None
	]

	cpu_values = [
		e['cpuPercent']
		for e in usage
	]

	memory_values = [
		e['memoryMB']
		for e in usage
	]
	avg_cpu_percent, resource_coverage_ms = time_weighted_resource_mean(
		usage,
		'cpuPercent'
	)
	avg_memory_mb, _ = time_weighted_resource_mean(
		usage,
		'memoryMB'
	)

	return {
		'durationMs': request_data['totalExecutionTimeMs'],

		'totalRequests': request_data['totalRequests'],

		'successfulRequests': request_data['successfulRequests'],

		'failedRequests': request_data['failedRequests'],

		'avgLatencyMs': round(request_data['averageLatencyMs'], 2),

		'minLatencyMs': round(request_data['minLatencyMs'], 2),

		'maxLatencyMs': request_data['maxLatencyMs'],

		'p50LatencyMs': request_data['p50LatencyMs'],

		'p95LatencyMs': request_data['p95LatencyMs'],

		'p99LatencyMs': request_data['p99LatencyMs'],

		'avgThroughputReqPerSec': request_data['throughputReqPerSec'],

		'avgCpuPercent': round(avg_cpu_percent, 2)
		if avg_cpu_percent is not None else None,

		'maxCpuPercent': round(
			max(cpu_values), 2
		) if cpu_values else 0,

		'avgMemoryMB': round(avg_memory_mb, 2)
		if avg_memory_mb is not None else None,

		'avgInFlightRequests': round(
			request_data['averageInFlightRequests'], 2
		) if request_data.get('averageInFlightRequests') is not None else None,

		'maxInFlightRequests': request_data.get('maxInFlightRequests'),

		'resourceSampleCount': len(usage),
		'resourceCoverageMs': round(resource_coverage_ms, 2),

		'avgResourceSampleIntervalMs': round(
			statistics.mean(resource_intervals), 2
		) if resource_intervals else None,

		'maxMemoryMB': round(
			max(memory_values), 2
		) if memory_values else 0
	}


def calculate_global_summary(summary_data):
	global_summary = {}

	for protocol, runs in summary_data.items():

		if not runs:
			continue

		metrics = {
			'avgLatencyMs': [],
			'minLatencyMs': [],
			'maxLatencyMs': [],
			'p50LatencyMs': [],
			'p95LatencyMs': [],
			'p99LatencyMs': [],
			'avgThroughputReqPerSec': [],
			'avgCpuPercent': [],
			'maxCpuPercent': [],
			'avgMemoryMB': [],
			'maxMemoryMB': [],
			'avgInFlightRequests': [],
			'maxInFlightRequests': []
		}

		for summary in runs.values():
			for metric in metrics:
				value = summary.get(metric)
				if value is not None:
					metrics[metric].append(value)

		global_summary[protocol] = {}

		for metric_name, values in metrics.items():
			if values:
				global_summary[protocol][metric_name] = summarize_runs(values)

	return global_summary


def create_latency_graph(results, output_path):

	latency_ms = [
		r['latencyMs']
		for r in results
	]

	request_ids = [r['request'] for r in results]

	n_points = 100

	block_size = max(
		1,
		len(results) // n_points
	)

	avg_request_ids = []
	avg_latencies = []

	for i in range(0, len(results), block_size):
		block_ids = request_ids[i:i + block_size]

		block_latencies = latency_ms[
			i:i + block_size
		]

		if block_ids and block_latencies:
			avg_request_ids.append(
				sum(block_ids) / len(block_ids)
			)

			avg_latencies.append(
				sum(block_latencies) / len(block_latencies)
			)

	plt.figure(figsize=(10, 4))

	plt.plot(
		avg_request_ids,
		avg_latencies,
		color='orange'
	)

	plt.title(
		f'Latência Média ({block_size} req/bloco)'
	)

	plt.xlabel('ID Médio do Bloco')
	plt.ylabel('Latência Média (ms)')
	plt.grid(True)

	plt.tight_layout()
	plt.savefig(output_path)
	plt.close()


def create_throughput_graph(results, output_path):
    start_times = [r['startTime'] for r in results]

    t0 = min(start_times)

    relative_times = [
        (t - t0) / 1000
        for t in start_times
    ]

    df = pd.DataFrame({
        'relative_time': relative_times
    })

    df['time_block'] = (
        df['relative_time']
        .astype(int)
    )

    throughput = (
        df.groupby('time_block')
        .size()
    )

    plt.figure(figsize=(10, 4))

    plt.plot(
        throughput.index,
        throughput.values,
        color='purple'
    )

    plt.title('Throughput')
    plt.xlabel('Tempo (s)')
    plt.ylabel('Requisições')
    plt.grid(True)

    plt.tight_layout()
    plt.savefig(output_path)
    plt.close()


def create_cpu_graph(usage, output_path):
	if not usage:
		plt.figure(figsize=(8, 4))
		plt.title('Uso de CPU (sem amostras disponíveis)')
		plt.xlabel('Tempo (s)')
		plt.ylabel('CPU (%)')
		plt.text(0.5, 0.5, 'Nenhuma amostra de recursos foi coletada',
			transform=plt.gca().transAxes, ha='center', va='center')
		plt.grid(True)
		plt.tight_layout()
		plt.savefig(output_path)
		plt.close()
		return

	timestamps = [
		e['timestamp']
		for e in usage
	]

	t0 = min(timestamps)

	relative_time = [
		(t - t0) / 1000
		for t in timestamps
	]

	cpu = [
		e['cpuPercent']
		for e in usage
	]

	plt.figure(figsize=(8, 4))

	plt.plot(
		relative_time,
		cpu,
		color='blue'
	)

	plt.title('Uso de CPU (100% = 1 núcleo lógico)')
	plt.xlabel('Tempo (s)')
	plt.ylabel('CPU (%)')
	plt.grid(True)

	if cpu:
		max_cpu = max(cpu)
		max_idx = cpu.index(max_cpu)

		plt.annotate(
			f'{max_cpu:.2f}%',
			(
				relative_time[max_idx],
				max_cpu
			),
			textcoords='offset points',
			xytext=(0, 10),
			ha='center',
			fontsize=8
		)

	plt.tight_layout()
	plt.savefig(output_path)
	plt.close()


def create_memory_graph(usage, output_path):
	if not usage:
		plt.figure(figsize=(8, 4))
		plt.title('Uso de Memória (sem amostras disponíveis)')
		plt.xlabel('Tempo (s)')
		plt.ylabel('Memória (MB)')
		plt.text(0.5, 0.5, 'Nenhuma amostra de recursos foi coletada',
			transform=plt.gca().transAxes, ha='center', va='center')
		plt.grid(True)
		plt.tight_layout()
		plt.savefig(output_path)
		plt.close()
		return

	timestamps = [
		e['timestamp']
		for e in usage
	]

	t0 = min(timestamps)

	relative_time = [
		(t - t0) / 1000
		for t in timestamps
	]

	memory = [
		e['memoryMB']
		for e in usage
	]

	plt.figure(figsize=(8, 4))

	plt.plot(
		relative_time,
		memory,
		color='green'
	)

	plt.title('Uso de Memória (MB)')
	plt.xlabel('Tempo (s)')
	plt.ylabel('Memória (MB)')
	plt.grid(True)

	if memory:
		max_mem = max(memory)
		max_idx = memory.index(max_mem)

		plt.annotate(
			f'{max_mem:.2f} MB',
			(
				relative_time[max_idx],
				max_mem
			),
			textcoords='offset points',
			xytext=(0, 10),
			ha='center',
			fontsize=8
		)

	plt.tight_layout()
	plt.savefig(output_path)
	plt.close()


def create_protocol_bar_graph(
	values,
	title,
	ylabel,
	output_path,
	color
):
	if not values:
		return

	sorted_items = sorted(values.items())

	protocols, metric_values = zip(*sorted_items)

	plt.figure(figsize=(10, 4))

	bars = plt.bar(
		protocols,
		metric_values,
		color=color
	)

	for bar in bars:
		height = bar.get_height()

		plt.text(
			bar.get_x() + bar.get_width() / 2,
			height,
			f'{height:.2f}',
			ha='center',
			va='bottom',
			fontsize=8
		)

	avg = statistics.mean(metric_values)

	plt.axhline(
		y=avg,
		linestyle='--',
		label=f'Média: {avg:.2f}'
	)

	plt.title(title)
	plt.xlabel('Protocolo')
	plt.ylabel(ylabel)
	plt.grid(axis='y')
	plt.legend()

	plt.tight_layout()
	plt.savefig(output_path)
	plt.close()


def clean_comparison_outputs():
	if os.path.isdir(PROCESSED_COMPARISONS_DIR):
		shutil.rmtree(PROCESSED_COMPARISONS_DIR)

	os.makedirs(PROCESSED_COMPARISONS_DIR, exist_ok=True)


def create_scenario_protocol_comparisons(comparison_summary):
	for scenario, protocols in comparison_summary.items():
		output_dir = os.path.join(
			PROCESSED_COMPARISONS_DIR,
			'scenarios',
			scenario
		)

		os.makedirs(output_dir, exist_ok=True)

		for metric_name, metric_config in COMPARISON_METRICS.items():
			values = {}

			for protocol, metrics in protocols.items():
				if metric_name not in metrics:
					continue

				values[protocol] = metrics[metric_name]['mean']

			create_protocol_bar_graph(
				values,
				f"{metric_config['title']} por Protocolo - {scenario}",
				metric_config['ylabel'],
				os.path.join(
					output_dir,
					metric_config['filename']
				),
				metric_config['color']
			)


def create_run_protocol_comparisons(run_summaries):
	for scenario, protocols in run_summaries.items():
		runs = sorted({
			run
			for protocol_runs in protocols.values()
			for run in protocol_runs.keys()
		})

		for run in runs:
			output_dir = os.path.join(
				PROCESSED_COMPARISONS_DIR,
				'runs',
				scenario,
				run
			)

			os.makedirs(output_dir, exist_ok=True)

			for metric_name, metric_config in COMPARISON_METRICS.items():
				values = {}

				for protocol, protocol_runs in protocols.items():
					if run not in protocol_runs:
						continue

					value = protocol_runs[run].get(metric_name)
					if value is not None:
						values[protocol] = value

				create_protocol_bar_graph(
					values,
					f"{metric_config['title']} por Protocolo - {scenario} / {run}",
					metric_config['ylabel'],
					os.path.join(
						output_dir,
						metric_config['filename']
					),
					metric_config['color']
				)


def calculate_overall_protocol_summary(run_summaries):
	metric_values_by_protocol = {}

	for protocols in run_summaries.values():
		for protocol, runs in protocols.items():
			if protocol not in metric_values_by_protocol:
				metric_values_by_protocol[protocol] = {
					metric_name: []
					for metric_name in COMPARISON_METRICS
				}

			for summary in runs.values():
				for metric_name in COMPARISON_METRICS:
					value = summary.get(metric_name)
					if value is not None:
						metric_values_by_protocol[protocol][metric_name].append(value)

	overall_summary = {}

	for protocol, metrics in metric_values_by_protocol.items():
		overall_summary[protocol] = {}

		for metric_name, values in metrics.items():
			if not values:
				continue

			overall_summary[protocol][metric_name] = {
				'mean': round(statistics.mean(values), 2),
				'min': round(min(values), 2),
				'max': round(max(values), 2),
				'stdev': round(
					statistics.stdev(values), 2
				) if len(values) > 1 else 0
			}

	return overall_summary


def create_overall_protocol_comparisons(overall_summary):
	output_dir = os.path.join(
		PROCESSED_COMPARISONS_DIR,
		'global'
	)

	os.makedirs(output_dir, exist_ok=True)

	for metric_name, metric_config in COMPARISON_METRICS.items():
		values = {}

		for protocol, metrics in overall_summary.items():
			if metric_name not in metrics:
				continue

			values[protocol] = metrics[metric_name]['mean']

		create_protocol_bar_graph(
			values,
			f"{metric_config['title']} por Protocolo - Geral",
			metric_config['ylabel'],
			os.path.join(
				output_dir,
				metric_config['filename']
			),
			metric_config['color']
		)


def format_report_number(value, decimals=2):
	return f'{value:.{decimals}f}'


def format_metric_ci(metric_summary):
	mean = format_report_number(metric_summary['mean'])
	stdev = format_report_number(metric_summary.get('stdev', 0))
	ci95 = metric_summary.get('ci95')
	if ci95 is None:
		return (
			f'{mean} ± {stdev} (IC95% indisponível; '
			f'n={metric_summary.get("n", 1)})'
		)
	return (
		f'{mean} ± {stdev} [{format_report_number(ci95["lower"])}; '
		f'{format_report_number(ci95["upper"])}]'
	)


def calculate_request_totals(protocol_runs):
	total_requests = sum(
		run['totalRequests']
		for run in protocol_runs.values()
	)
	successful_requests = sum(
		run['successfulRequests']
		for run in protocol_runs.values()
	)
	failed_requests = sum(
		run['failedRequests']
		for run in protocol_runs.values()
	)
	success_rate = (
		successful_requests / total_requests * 100
		if total_requests else 0
	)

	return {
		'totalRequests': total_requests,
		'successfulRequests': successful_requests,
		'failedRequests': failed_requests,
		'successRate': success_rate
	}


def find_best_protocol(protocols, metric_name, higher_is_better=False):
	values = {
		protocol: metrics[metric_name]['mean']
		for protocol, metrics in protocols.items()
		if metric_name in metrics
	}

	if not values:
		return None

	selector = max if higher_is_better else min
	return selector(values, key=values.get)


def create_global_comparison_report(comparison_summary, run_summaries):
	output_dir = os.path.join(
		PROCESSED_COMPARISONS_DIR,
		'global'
	)
	os.makedirs(output_dir, exist_ok=True)

	winning_metrics = {
		'avgLatencyMs': ('latência média', False),
		'p95LatencyMs': ('latência p95', False),
		'p99LatencyMs': ('latência p99', False),
		'avgThroughputReqPerSec': ('throughput', True),
		'avgCpuPercent': ('CPU média', False),
		'avgMemoryMB': ('memória média', False)
	}
	wins = {}
	lines = [
		'# Relatório comparativo de protocolos',
		'',
		'Este relatório é gerado automaticamente a partir das execuções '
		'disponíveis em `data/raw`.',
		'',
		'Valores de latência menores são melhores; throughput maior é '
		'melhor. CPU e memória representam o custo do lado servidor e da '
		'infraestrutura obrigatória medida. No MQTT, isso inclui aplicação '
		'e broker.',
		'Os IC de 95% usam a distribuição t de Student sobre as execuções '
		'independentes de cada cenário/protocolo; operações dentro de uma run '
		'não são tratadas como repetições independentes.',
		'',
		'## Resumo por cenário',
		''
	]

	for scenario, protocols in comparison_summary.items():
		lines.extend([
			f'### {scenario}',
			'',
			'| Protocolo | Execuções | Sucesso | Latência média (ms), média ± DP, IC95% | '
			'p50 (ms), média ± DP, IC95% | p95 (ms), média ± DP, IC95% | '
			'p99 (ms), média ± DP, IC95% | Throughput (req/s), média ± DP, IC95% | '
			'CPU média (%), média ± DP, IC95% | Memória média (MB), média ± DP, IC95% |',
			'|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|'
		])

		for protocol in sorted(protocols):
			metrics = protocols[protocol]
			protocol_runs = run_summaries.get(scenario, {}).get(protocol, {})
			totals = calculate_request_totals(protocol_runs)
			lines.append(
				f'| {protocol} | {len(protocol_runs)} | '
				f"{format_report_number(totals['successRate'])}% "
				f"({totals['successfulRequests']}/{totals['totalRequests']}) | "
				f"{format_metric_ci(metrics['avgLatencyMs'])} | "
				f"{format_metric_ci(metrics['p50LatencyMs'])} | "
				f"{format_metric_ci(metrics['p95LatencyMs'])} | "
				f"{format_metric_ci(metrics['p99LatencyMs'])} | "
				f"{format_metric_ci(metrics['avgThroughputReqPerSec'])} | "
				f"{format_metric_ci(metrics['avgCpuPercent']) if 'avgCpuPercent' in metrics else 'indisponível'} | "
				f"{format_metric_ci(metrics['avgMemoryMB']) if 'avgMemoryMB' in metrics else 'indisponível'} |"
			)

		if any(
			'avgInFlightRequests' in metrics
			for metrics in protocols.values()
		):
			lines.extend([
				'',
				'**Concorrência efetiva registrada** — média e IC95% da '
				'ocupação temporal; pico é a média dos máximos observados por run.',
				'',
				'| Protocolo | Operações médias em voo, média ± DP, IC95% | '
				'Pico em voo por run, média ± DP, IC95% |',
				'|---|---:|---:|'
			])
			for protocol in sorted(protocols):
				metrics = protocols[protocol]
				average_in_flight = metrics.get('avgInFlightRequests')
				peak_in_flight = metrics.get('maxInFlightRequests')
				lines.append(
					f'| {protocol} | '
					f"{format_metric_ci(average_in_flight) if average_in_flight is not None else 'indisponível'} | "
					f"{format_metric_ci(peak_in_flight) if peak_in_flight is not None else 'indisponível'} |"
			)

		lines.extend(['', '**Destaques:**', ''])
		for metric_name, (label, higher_is_better) in winning_metrics.items():
			winner = find_best_protocol(
				protocols,
				metric_name,
				higher_is_better
			)
			if winner is None:
				continue

			wins[winner] = wins.get(winner, 0) + 1
			value = protocols[winner][metric_name]['mean']
			lines.append(
				f'- Melhor {label}: **{winner}** '
				f'({format_report_number(value)}).'
			)

		lines.append('')

	lines.extend([
		'## Contagem de destaques',
		'',
		'Esta contagem informa quantas vezes cada protocolo obteve o melhor '
		'valor nas métricas acima. Ela não constitui uma classificação geral, '
		'pois as métricas têm significados e prioridades diferentes.',
		'',
		'| Protocolo | Destaques |',
		'|---|---:|'
	])

	for protocol, count in sorted(
		wins.items(),
		key=lambda item: (-item[1], item[0])
	):
		lines.append(f'| {protocol} | {count} |')

	lines.extend([
		'',
		'## Notas para interpretação',
		'',
		'- Compare os protocolos prioritariamente dentro do mesmo cenário.',
		'- Médias globais entre cenários com cargas diferentes não representam '
		'um workload único e não devem definir sozinhas um vencedor.',
		'- Resultados com apenas uma execução não permitem avaliar a variação '
		'entre repetições.',
		'- CPU acima de 100% pode representar o uso de mais de um núcleo lógico.',
		'- O relatório descreve os resultados observados; diferenças de modelo '
		'de conexão e arquitetura devem ser consideradas na análise metodológica.',
		''
	])

	report_path = os.path.join(output_dir, GLOBAL_REPORT_FILE)
	with open(report_path, 'w') as report_file:
		report_file.write('\n'.join(lines))

	print(f'Relatório comparativo salvo em: {report_path}')


def process_run(run_dir, output_dir):
	request_results_path = os.path.join(
		run_dir,
		REQUEST_RESULTS_FILE
	)

	resource_usage_path = os.path.join(
		run_dir,
		RESOURCE_USAGE_FILE
	)

	if not os.path.exists(request_results_path):
		print(f'Skipping {run_dir}: REQUEST_RESULTS_FILE não encontrado')
		return None

	if not os.path.exists(resource_usage_path):
		print(f'Skipping {run_dir}: RESOURCE_USAGE_FILE não encontrado')
		return None

	request_data = load_json(
		request_results_path
	)

	usage_data = load_json(
		resource_usage_path
	)
	usage_data = clip_resource_samples_to_run(
		request_data,
		usage_data
	)

	results = request_data['results']

	os.makedirs(output_dir, exist_ok=True)

	create_latency_graph(
		results,
		os.path.join(
			output_dir,
			'latency.png'
		)
	)

	create_throughput_graph(
		results,
		os.path.join(
			output_dir,
			'throughput.png'
		)
	)

	create_cpu_graph(
		usage_data,
		os.path.join(
			output_dir,
			'cpu.png'
		)
	)

	create_memory_graph(
		usage_data,
		os.path.join(
			output_dir,
			'memory.png'
		)
	)

	summary = calculate_summary(
		request_data,
		usage_data
	)

	print(f'Gráficos gerados em: {output_dir}')

	return summary


def process_scenario(scenario):
	scenario_path = os.path.join(
		RAW_DATA_DIR,
		scenario
	)

	scenario_runs_dir = os.path.join(
		PROCESSED_RUNS_DIR,
		scenario
	)

	aggregate_dir = os.path.join(
		PROCESSED_AGGREGATES_DIR,
		scenario
	)

	os.makedirs(aggregate_dir, exist_ok=True)

	summary_data = {}

	runs = sorted(os.listdir(scenario_path))

	for run in runs:
		run_path = os.path.join(
			scenario_path,
			run
		)

		protocols = sorted(
			os.listdir(run_path)
		)

		for protocol in protocols:

			protocol_path = os.path.join(
				run_path,
				protocol
			)

			if not os.path.isdir(protocol_path):
				continue

			output_dir = os.path.join(
				scenario_runs_dir,
				run,
				protocol
			)

			summary = process_run(
				protocol_path,
				output_dir
			)

			if protocol not in summary_data:
				summary_data[protocol] = {}

			if summary:
				summary_data[protocol][run] = summary

	summary_output_path = os.path.join(
		aggregate_dir,
		SUMMARY_FILE
	)

	save_json(
		summary_output_path,
		summary_data
	)

	global_summary = calculate_global_summary(
		summary_data
	)

	global_summary_output_path = os.path.join(
		aggregate_dir,
		GLOBAL_SUMMARY_FILE
	)

	save_json(
		global_summary_output_path,
		global_summary
	)

	print(f'Summary salvo em: {summary_output_path}')

	print(
		f'Global summary salvo em: '
		f'{global_summary_output_path}'
	)


def main():
	scenarios = sorted(
		os.listdir(RAW_DATA_DIR),
		key=scenario_sort_key
	)

	for scenario in scenarios:
		scenario_path = os.path.join(
			RAW_DATA_DIR,
			scenario
		)

		if not os.path.isdir(scenario_path):
			continue

		process_scenario(scenario)

	clean_comparison_outputs()

	comparison_summary = (build_comparison_summary())

	save_comparison_summary(comparison_summary)

	run_summaries = load_all_run_summaries()

	create_scenario_protocol_comparisons(
		comparison_summary
	)

	create_run_protocol_comparisons(
		run_summaries
	)

	overall_summary = calculate_overall_protocol_summary(
		run_summaries
	)

	save_json(
		os.path.join(
			PROCESSED_COMPARISONS_DIR,
			'global-protocol-summary.json'
		),
		overall_summary
	)

	create_overall_protocol_comparisons(
		overall_summary
	)

	create_global_comparison_report(
		comparison_summary,
		run_summaries
	)


if __name__ == '__main__':
	main()
