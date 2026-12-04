import { spawn, spawnSync, execSync } from 'child_process';
import http from 'http';
import path from 'path';
import fs from 'fs';
import { randomBytes } from 'crypto';

const PROTOCOLS: Protocol[] = [
	'http',
	'websocket',
	'grpc',
	'mqtt',
];
const PROTOCOL_CONFIG = {
	http: {
		serverContainerName: 'http-server',
		clientContainerName: 'http-client',
		clientScript: 'protocols/http/client.ts',
		target: 'http-server:3000',
		healthUrl: 'http://localhost:3000/health',
	},

	websocket: {
		serverContainerName: 'websocket-server',
		clientContainerName: 'websocket-client',
		clientScript: 'protocols/websocket/client.ts',
		target: 'ws://websocket-server:3000',
		healthUrl: 'http://localhost:3000/health',
	},

	grpc: {
		serverContainerName: 'grpc-server',
		clientContainerName: 'grpc-client',
		clientScript: 'protocols/grpc/client.ts',
		target: 'grpc-server:50051',
		healthUrl: '',
	},

	mqtt: {
		serverContainerName: 'mqtt-server',
		clientContainerName: 'mqtt-client',
		clientScript: 'protocols/mqtt/client.ts',
		target: 'mqtt://mqtt-server:1883',
		healthUrl: '',
	},
} as const;
type Protocol = keyof typeof PROTOCOL_CONFIG;
type WorkLoad = { requests: number; payloadKB: number; concurrency: number; }[]
const RAW_DATA_DIR = path.resolve('data/raw');

type ContainerStatsSample = {
	timestamp: number;
	cpuPercent: number;
	memoryMB: number;
	elapsedMs: number;
	intervalSincePreviousMs: number | null;
};

function sleep(ms: number) {
	return new Promise(resolve => setTimeout(resolve, ms));
}

function createSeededRandom(seed: number): () => number {
	let state = seed >>> 0;
	return () => {
		state = (Math.imul(1664525, state) + 1013904223) >>> 0;
		return state / 0x100000000;
	};
}

function shuffledProtocols(
	protocols: Protocol[],
	random: () => number
): Protocol[] {
	const shuffled = [...protocols];
	for (let index = shuffled.length - 1; index > 0; index--) {
		const swapIndex = Math.floor(random() * (index + 1));
		[shuffled[index], shuffled[swapIndex]] = [
			shuffled[swapIndex],
			shuffled[index]
		];
	}
	return shuffled;
}

async function collectContainerStats(
	containerName: string,
	collectingFlag: () => boolean,
	startedAt: number
): Promise<ContainerStatsSample[]> {
	return new Promise((resolve) => {
		const stats: ContainerStatsSample[] = [];
		let previousSampleAt: number | null = null;
		let pendingText = '';
		let stopped = false;
		let forceKillTimer: NodeJS.Timeout | undefined;
		const child = spawn('docker', [
			'stats',
			'--format',
			'{{.CPUPerc}};{{.MemUsage}}',
			containerName
		], { stdio: ['ignore', 'pipe', 'pipe'] });
		child.stdout.setEncoding('utf8');
		child.stderr.setEncoding('utf8');
		child.stderr.on('data', chunk => console.error(String(chunk).trim()));
		child.stdout.on('data', chunk => {
			// docker stats renders a live terminal view even when stdout is piped.
			// Treat ANSI control sequences as row boundaries so each formatted
			// sample reaches the parser without cursor-control bytes attached.
			pendingText += String(chunk).replace(/\u001b\[[0-?]*[ -/]*[@-~]/g, '\n');
			const lines = pendingText.split(/\r?\n/);
			pendingText = lines.pop() || '';
			for (const line of lines) {
				if (!collectingFlag() || !line.trim()) continue;
				const sample = parseContainerStatsLine(line);
				if (!sample) continue;
				// The Docker stats TTY renderer can emit the same refreshed row
				// twice. Both arrive in the same millisecond; keep one observation.
				if (sample.timestamp === previousSampleAt) continue;
				sample.elapsedMs = sample.timestamp - startedAt;
				sample.intervalSincePreviousMs = previousSampleAt === null
					? null
					: sample.timestamp - previousSampleAt;
				stats.push(sample);
				previousSampleAt = sample.timestamp;
			}
		});
		const stop = () => {
			if (!collectingFlag() && !stopped) {
				stopped = true;
				child.kill('SIGTERM');
				forceKillTimer = setTimeout(() => {
					if (child.exitCode === null && child.signalCode === null) {
						child.kill('SIGKILL');
					}
				}, 2000);
			}
		};
		const stopTimer = setInterval(stop, 100);
		child.on('error', error => {
			console.error(`Erro ao coletar métricas do container ${containerName}:`, error);
		});
		child.on('close', () => {
			clearInterval(stopTimer);
			if (forceKillTimer) clearTimeout(forceKillTimer);
			resolve(stats);
		});
	});
}

function parseContainerStatsLine(line: string): ContainerStatsSample | null {
	const [cpuText, memoryText] = line.trim().split(';');
	if (!cpuText || !memoryText) return null;
	const cpuPercent = parseFloat(cpuText.replace('%', '').replace(',', '.'));
	const memoryUsed = memoryText.split('/')[0].trim();
	const value = parseFloat(memoryUsed.replace(',', '.'));
	let memoryMB = 0;
	if (memoryUsed.endsWith('GiB')) memoryMB = value * 1024;
	else if (memoryUsed.endsWith('MiB')) memoryMB = value;
	else if (memoryUsed.endsWith('KiB')) memoryMB = value / 1024;
	else if (memoryUsed.endsWith('B')) memoryMB = value / 1024 / 1024;
	if (!Number.isFinite(cpuPercent) || !Number.isFinite(memoryMB)) return null;
	return {
		timestamp: Date.now(),
		cpuPercent,
		memoryMB,
		elapsedMs: 0,
		intervalSincePreviousMs: null
	};
}

function runDockerComposeUp(protocol: Protocol): Promise<void> {
	return new Promise((resolve, reject) => {
		const config = PROTOCOL_CONFIG[protocol];

		const services = [
			config.serverContainerName,
			config.clientContainerName
		];

		console.log(`Subindo serviços do protocolo ${protocol}: ${services.join(', ')}...`);

		const up = spawn(
			'docker',
			[
				'compose',
				'up',
				'-d',
				...services
			],
			{ stdio: 'inherit' }
		);

		up.on('close', (code) => {
			if (code === 0) resolve();
			else reject(new Error(`docker compose up terminou com código ${code}`));
		});
	});
}

function buildDockerImages(quiet = true): Promise<void> {
	return new Promise((resolve, reject) => {
		console.log('Construindo imagens Docker antes da execução. Aguarde...');

		const args = [
			'compose',
			'build'
		];

		if (quiet) {
			args.push('--quiet');
		}

		const build = spawn(
			'docker',
			args,
			{
				stdio: quiet ? 'ignore' : 'inherit'
			}
		);

		build.on('close', (code) => {
			if (code === 0) {
				console.log('Imagens Docker construídas.\n');
				resolve();
			} else {
				reject(new Error(`docker compose build terminou com código ${code}`));
			}
		});
	});
}

function waitForContainerRunning(containerName: string, timeoutMs = 10000): Promise<void> {
	return new Promise((resolve, reject) => {
		const start = Date.now();
		const interval = setInterval(() => {
			const status = spawnSync('docker', ['inspect', '-f', '{{.State.Running}}', containerName]);
			const isRunning = status.stdout.toString().trim() === 'true';

			if (isRunning) {
				clearInterval(interval);
				resolve();
			} else if (Date.now() - start > timeoutMs) {
				clearInterval(interval);
				reject(new Error(`Timeout: ${containerName} não ficou pronto`));
			}
		}, 500);
	});
}

function waitForServerHealth(url: string, timeoutMs = 10000): Promise<void> {
	console.log('Aguardando servidor responder...');
	return new Promise((resolve, reject) => {
		const start = Date.now();

		const check = () => {
			http.get(url, (res) => {
				if (res.statusCode === 200) {
					console.log('Servidor OK');
					resolve();
				} else {
					retry();
				}
			}).on('error', retry);
		};

		const retry = () => {
			if (Date.now() - start > timeoutMs) {
				reject(new Error('Tempo limite ao aguardar o servidor.'));
			} else {
				setTimeout(check, 500);
			}
		};

		check();
	});
}

function waitForGrpcServer(
	containerName: string,
	timeoutMs = 10000
): Promise<void> {

	console.log('Aguardando servidor gRPC responder...');

	return waitForDockerExecSuccess(
		containerName,
		[
			'node',
			'-e',
			'const net=require("net");const s=net.connect(50051,"127.0.0.1",()=>process.exit(0));s.on("error",()=>process.exit(1));setTimeout(()=>process.exit(1),1000);'
		],
		timeoutMs,
		'servidor gRPC'
	);
}

function waitForMqttServer(
	containerName: string,
	timeoutMs = 10000
): Promise<void> {

	console.log('Aguardando broker e aplicação MQTT responderem...');

	return waitForDockerExecSuccess(
		containerName,
		[
			'test',
			'-f',
			'/tmp/mqtt-app-ready'
		],
		timeoutMs,
		'stack MQTT'
	);
}

function waitForDockerExecSuccess(
	containerName: string,
	command: string[],
	timeoutMs: number,
	label: string
): Promise<void> {
	return new Promise((resolve, reject) => {
		const start = Date.now();
		const interval = setInterval(() => {
			const status = spawnSync(
				'docker',
				[
					'exec',
					containerName,
					...command
				],
				{
					stdio: 'ignore'
				}
			);

			if (status.status === 0) {
				clearInterval(interval);
				console.log(`${label} OK`);
				resolve();
			} else if (Date.now() - start > timeoutMs) {
				clearInterval(interval);
				reject(new Error(`Timeout: ${label} não ficou pronto`));
			}
		}, 500);
	});
}

async function waitForProtocolReady(protocol: Protocol): Promise<void> {
	const config = PROTOCOL_CONFIG[protocol];

	await waitForContainerRunning(config.serverContainerName, 10000);
	await waitForContainerRunning(config.clientContainerName, 10000);

	if (protocol === 'grpc') {
		await waitForGrpcServer(config.serverContainerName);
		return;
	}

	if (protocol === 'mqtt') {
		await waitForMqttServer(config.serverContainerName);
		return;
	}

	if (config.healthUrl) {
		await waitForServerHealth(config.healthUrl);
		return;
	}

	console.log(`Protocolo ${protocol} não usa health check...`);
}

function cleanupDocker() {
	console.log('Limpando containers...\n');
	try {
		execSync('docker compose down --remove-orphans', { stdio: 'inherit' });
		console.log('Containers removidos\n');
	} catch (err) {
		console.error('Erro ao remover containers:', err);
	}
}

async function runPythonAnalysis(): Promise<void> {
	console.log('Todos os testes concluídos. Executando análise de métricas...\n');
	try {
		await execSync('python3 analysis/analyze_metrics.py', { stdio: 'inherit' });
		console.log('\nTodas as análises foram concluídas.');
	} catch (err) {
		console.error('Erro ao executar script de análise:', err);
	}
}

function runClientContainer(
	requests: number,
	payloadKB: number,
	concurrency: number,
	requestTimeoutMs: number,
	requestResultsPathContainer: string,
	protocol: Protocol,
	requireFullSuccess = false
): Promise<void> {
	return new Promise((resolve, reject) => {

		const child = spawn(
			'docker',
			[
				'exec',
				'-e',
				`TOTAL_REQUESTS=${requests}`,
				'-e',
				`PAYLOAD_KB=${payloadKB}`,
				`-e`,
				`CONCURRENCY=${concurrency}`,
				`-e`,
				`REQUEST_TIMEOUT_MS=${requestTimeoutMs}`,
				'-e',
				`TARGET=${PROTOCOL_CONFIG[protocol].target}`,
				'-e',
				`OUTPUT_PATH=${requestResultsPathContainer}`,
				PROTOCOL_CONFIG[protocol].clientContainerName,
				'npx',
				'ts-node',
				PROTOCOL_CONFIG[protocol].clientScript
			],
			{
				stdio: 'inherit'
			}
		);

		child.on('close', (code) => {
			if (code === 0) {
				if (requireFullSuccess) {
					const auditScript = [
						`const r = require(${JSON.stringify(requestResultsPathContainer)});`,
						`if (r.totalRequests !== ${requests} || r.successfulRequests !== ${requests} || r.failedRequests !== 0) process.exit(1);`
					].join(' ');
					const audit = spawnSync('docker', [
						'exec',
						PROTOCOL_CONFIG[protocol].clientContainerName,
						'node',
						'-e',
						auditScript
					], { stdio: 'inherit' });
					if (audit.status !== 0) {
						reject(new Error(`Warm-up ${protocol} incompleto ou com falhas`));
						return;
					}
				}
				resolve();
			} else {
				reject(
					new Error(
						`Client container saiu com código ${code}`
					)
				);
			}
		});
	});
}

function showWorkload(workloadConfig: WorkLoad) {
	workloadConfig.forEach(
		(
			workload: {
				requests: number;
				payloadKB: number;
				concurrency: number;
			},
			index: number
		) => {
			console.log(
				`${index + 1}. ` +
				`${workload.requests} req | ` +
				`${workload.payloadKB} KB | ` +
				`concorrência ${workload.concurrency}`
			);
		}
	);

	console.log('');
}

async function cleanDataDirectories() {
	const rawDir = path.resolve(__dirname, '../data/raw');
	const processedDir = path.resolve(__dirname, '../data/processed');

	console.log('Limpando diretórios de dados...');

	fs.rmSync(rawDir, {
		recursive: true,
		force: true
	});

	fs.rmSync(processedDir, {
		recursive: true,
		force: true
	});

	fs.mkdirSync(rawDir, {
		recursive: true
	});

	fs.mkdirSync(processedDir, {
		recursive: true
	});

	console.log('Diretórios limpos.\n');
}

function pruneUnusedScenarioDirectories(
	parentDirectory: string,
	activeScenarios: Set<string>
) {
	if (!fs.existsSync(parentDirectory)) return;

	for (const entry of fs.readdirSync(parentDirectory, { withFileTypes: true })) {
		if (
			!entry.isDirectory() ||
			!/^\d+req-\d+kb-\d+conc$/.test(entry.name) ||
			activeScenarios.has(entry.name)
		) {
			continue;
		}

		const scenarioPath = path.join(parentDirectory, entry.name);
		fs.rmSync(scenarioPath, { recursive: true, force: true });
		console.log(`Cenário fora do workload removido: ${scenarioPath}`);
	}
}

function pruneUnusedScenarios(workloadConfig: WorkLoad) {
	const activeScenarios = new Set(
		workloadConfig.map(({ requests, payloadKB, concurrency = 1 }) =>
			`${requests}req-${payloadKB}kb-${concurrency}conc`
		)
	);
	const processedDir = path.resolve(__dirname, '../data/processed');

	pruneUnusedScenarioDirectories(RAW_DATA_DIR, activeScenarios);
	for (const relativeDir of [
		'aggregates',
		'runs',
		'comparisons/scenarios',
		'comparisons/runs'
	]) {
		pruneUnusedScenarioDirectories(
			path.join(processedDir, relativeDir),
			activeScenarios
		);
	}
}

async function orchestrate() {
	const settingsPath = path.resolve(__dirname,'../config/test-settings.json');

	const testSettings = JSON.parse(fs.readFileSync(settingsPath, 'utf-8'));
	const workloadPath = path.resolve(__dirname,'../config/workload.json');
	const workloadConfig = JSON.parse(fs.readFileSync(workloadPath, 'utf-8'));

	if (testSettings.cleanupBeforeRun === true) {
		await cleanDataDirectories()
	} else {
		fs.mkdirSync(path.resolve(__dirname, '../data/raw'), {
			recursive: true
		});

		fs.mkdirSync(path.resolve(__dirname, '../data/processed'), {
			recursive: true
		});

		if (testSettings.removeUnusedScenariosBeforeRun === true) {
			pruneUnusedScenarios(workloadConfig);
		}
	}

	const repetitions = testSettings.repetitions || 1;

	const waitAfterStartupMs = testSettings.waitAfterStartupMs || 0;
	const warmupRequests = testSettings.warmupRequests || 0;
	const waitAfterWarmupMs = testSettings.waitAfterWarmupMs || 0;

	const requestTimeoutMs = testSettings.requestTimeoutMs || 5000;

	if (testSettings.buildImagesBeforeRun !== false) {
		await buildDockerImages(testSettings.quietDockerBuild !== false);
	}

	const protocolOrderSeed = Number.isInteger(testSettings.protocolOrderSeed)
		? testSettings.protocolOrderSeed >>> 0
		: randomBytes(4).readUInt32BE(0);
	const random = createSeededRandom(protocolOrderSeed);
	const protocolOrderLog: {
		scenario: string;
		run: number;
		order: Protocol[];
	}[] = [];
	const experimentMetadataPath = path.join(RAW_DATA_DIR, 'experiment-metadata.json');
	const experimentMetadata = {
		generatedAt: new Date().toISOString(),
		protocolOrderSeed,
		randomizeProtocolOrder: testSettings.randomizeProtocolOrder !== false,
		warmupRequests,
		waitAfterStartupMs,
		waitAfterWarmupMs,
		resourceSamplingMode: 'docker-stats-stream; interval recorded per sample',
		protocolOrders: protocolOrderLog
	};
	fs.writeFileSync(experimentMetadataPath, JSON.stringify(experimentMetadata, null, 2));

	console.log('\nCargas de trabalho identificadas:\n');

	showWorkload(workloadConfig)

	for (const workload of workloadConfig) {
		const {
			requests,
			payloadKB,
			concurrency = 1
		} = workload;

		for (let run = 1; run <= repetitions; run++) {
			const scenarioName = `${requests}req-${payloadKB}kb-${concurrency}conc`;
			const runProtocols = testSettings.randomizeProtocolOrder === false
				? [...PROTOCOLS]
				: shuffledProtocols(PROTOCOLS, random);
			protocolOrderLog.push({ scenario: scenarioName, run, order: runProtocols });
			fs.writeFileSync(experimentMetadataPath, JSON.stringify(experimentMetadata, null, 2));

			for (const protocol of runProtocols) {
				const runName = `run-${run}`;
				const scenarioDir = path.join(RAW_DATA_DIR,scenarioName,runName,protocol);

				const requestResultsPathHost = path.join(
					scenarioDir,
					'request-results.json'
				);

				const requestResultsPathContainer = requestResultsPathHost.replace(
					path.resolve('data'),
					'/app/data'
				);

				const resourceUsagePath = path.join(scenarioDir,'resource-usage.json');
				let collecting = false;
				let statsPromise: Promise<ContainerStatsSample[]> | undefined;

				try {
					console.log(`\n[RUN ${run}/${repetitions}] ${scenarioName}`);

					fs.mkdirSync(scenarioDir, {recursive: true,});

					await runDockerComposeUp(protocol);
					await waitForProtocolReady(protocol);

					if (waitAfterStartupMs > 0) {
						console.log(`Aguardando ${waitAfterStartupMs}ms antes do início do teste...`);
						await sleep(waitAfterStartupMs);
					}

					if (warmupRequests > 0) {
						console.log(`Executando warm-up de ${warmupRequests} operações fora da medição...`);
						await runClientContainer(
							warmupRequests,
							payloadKB,
							concurrency,
							requestTimeoutMs,
							`/tmp/protocol-warmup-${protocol}.json`,
							protocol,
							true
						);
						if (waitAfterWarmupMs > 0) {
							await sleep(waitAfterWarmupMs);
						}
					}

					console.log(`Executando teste: [${requests} requisições, ${payloadKB} KB, concorrência ${concurrency}]. Aguarde...`);

					collecting = true;
					const collectingFlag = () => collecting;
					const measurementStartedAt = Date.now();
					statsPromise = collectContainerStats(
						PROTOCOL_CONFIG[protocol].serverContainerName,
						collectingFlag,
						measurementStartedAt
					);

					await runClientContainer(requests, payloadKB, concurrency, requestTimeoutMs, requestResultsPathContainer, protocol);

					console.log(`Teste: [${requests} requisições, ${payloadKB} KB, concorrência ${concurrency}] finalizado!`);

					collecting = false;

				} catch (err) {
					console.error(`Erro durante ${runName}:`,err);
				} finally {
					collecting = false;
					if (statsPromise) {
						const metrics = await statsPromise;
						fs.writeFileSync(resourceUsagePath, JSON.stringify(metrics, null, 2));
						console.log(`Uso de recursos computacionais salvo em ${resourceUsagePath}`);
					}
					cleanupDocker();
				}
			}
		}
	}

	runPythonAnalysis();

}

orchestrate();
