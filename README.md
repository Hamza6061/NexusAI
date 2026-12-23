# NexusAI
A production-oriented agentic AI platform integrating large language models, retrieval-augmented generation, intelligent agents and automated workflows.

## Offline agent evaluation

Run the deterministic, cost-free agent regression suite:

```bash
python -m nexusai.agent_evaluation
python -m nexusai.agent_evaluation --json
```

See [agent evaluation and benchmarking](docs/architecture/agent-evaluation.md)
for the synthetic fixture catalogue, report format, limitations and usage.
These checks do not measure live model reasoning quality or provider latency.

## Operational monitoring

The private administrator dashboard includes process-local request, latency,
routing and tool execution metrics. See
[operational metrics](docs/architecture/operational-metrics.md) for access,
privacy boundaries and interpretation.
