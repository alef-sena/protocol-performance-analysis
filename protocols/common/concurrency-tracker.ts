export type ConcurrencySummary = {
	averageInFlightRequests: number;
	maxInFlightRequests: number;
};

/** Integrates active request count over the measured interval using monotonic timestamps. */
export class ConcurrencyTracker {
	private activeRequests = 0;
	private maxInFlightRequests = 0;
	private activeRequestNanoseconds = 0;
	private measurementStartedAt: bigint | null = null;
	private lastUpdatedAt: bigint | null = null;

	startMeasurement(at: bigint): void {
		this.activeRequests = 0;
		this.maxInFlightRequests = 0;
		this.activeRequestNanoseconds = 0;
		this.measurementStartedAt = at;
		this.lastUpdatedAt = at;
	}

	requestStarted(at: bigint): void {
		this.updateArea(at);
		this.activeRequests += 1;
		this.maxInFlightRequests = Math.max(
			this.maxInFlightRequests,
			this.activeRequests
		);
	}

	requestFinished(at: bigint): void {
		if (this.activeRequests <= 0) {
			throw new Error('Não há requisição em andamento para finalizar');
		}

		this.updateArea(at);
		this.activeRequests -= 1;
	}

	finishMeasurement(at: bigint): ConcurrencySummary {
		if (this.measurementStartedAt === null) {
			throw new Error('A medição de concorrência não foi iniciada');
		}
		if (this.activeRequests !== 0) {
			throw new Error(
				`A medição terminou com ${this.activeRequests} requisições em andamento`
			);
		}

		this.updateArea(at);
		const durationNanoseconds = Number(at - this.measurementStartedAt);
		if (durationNanoseconds <= 0) {
			throw new Error('A duração da medição deve ser positiva');
		}

		return {
			averageInFlightRequests:
				this.activeRequestNanoseconds / durationNanoseconds,
			maxInFlightRequests: this.maxInFlightRequests
		};
	}

	private updateArea(at: bigint): void {
		if (this.lastUpdatedAt === null) {
			throw new Error('A medição de concorrência não foi iniciada');
		}

		const elapsedNanoseconds = at - this.lastUpdatedAt;
		if (elapsedNanoseconds < BigInt(0)) {
			throw new Error('Os timestamps de concorrência devem ser monotônicos');
		}

		this.activeRequestNanoseconds +=
			this.activeRequests * Number(elapsedNanoseconds);
		this.lastUpdatedAt = at;
	}
}
