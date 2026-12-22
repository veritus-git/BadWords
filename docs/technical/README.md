<!--
Copyright (c) 2026 Szymon Wolarz
Licensed under the MIT License. See LICENSE file in the project root for full license information.
-->

# BadWords Technical Documentation

This folder contains lightweight technical documentation covering BadWords's internal architecture, data flow, ASR v2 pipeline, and DaVinci Resolve IPC mechanisms.

> Looking for end-user instructions on how to install and edit with BadWords? See the [User Guide](../guide/README.md) or browse the searchable manual at [badwords.dev/docs](https://badwords.dev/docs).

## Contents

1. [Architecture & Data Flow Overview](01-architecture-and-data-flow.md) - Three-zone architecture, ASR v2 pipeline, in-RAM timeline engine, and DaVinci Resolve Bridge IPC.
2. [Future Architecture Note: Optional Local Semantic Vector Engine (ONNX INT8)](02-future-semantic-onnx-engine.md) - Future standalone roadmap item (outside `ROADMAP_CEMENTING.md`) with 5-model CPU benchmarks, 5 BadWords use cases, and mandatory safety guardrails.
