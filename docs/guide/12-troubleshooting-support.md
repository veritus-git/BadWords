<!--
doc-meta:
  title: Troubleshooting & Support
  nav_title: 12. Troubleshooting & Support
  slug: troubleshooting
  keywords: troubleshooting bug support reddit buy me a coffee contact email issues cuda cublas bridge crash
  order: 12
-->

# 12. Troubleshooting & Support

Quick fixes for the most common setup and editing issues:

- **DaVinci Resolve Free 21.1+ shows "No connection":** Open your project in DaVinci Resolve and run **Workspace -> Scripts -> BadWords Bridge** once per Resolve session, leaving it running while BadWords connects.
- **Model download fails or stalls:** Check firewall/antivirus rules, confirm ~5 GB of free disk space, and ensure your BadWords install folder is writable. You can also re-run the installer and select **[2] Repair Installation** (see [Installation & Setup Options](02-installation.md)).
- **NVIDIA CUDA not active or missing DLLs:** Update NVIDIA drivers to version `525+`. If CUDA is unavailable on your GPU, BadWords automatically falls back to Vulkan, Apple MLX, or CPU mode without losing features.
- **Stuttering 4K/8K preview in File Mode:** Lower the **Generate Proxy For** threshold in [Settings](11-settings-and-shortcuts.md) (for example to *Above 720p* or *All videos*).

> [!NOTE]
> **Need help or want to support BadWords?**
> Use **Settings -> Support & Feedback** inside the app to send scrubbed logs directly, post on [r/badwordsapp](https://www.reddit.com/r/badwordsapp), open a [GitHub Issue](https://github.com/veritus-git/BadWords/issues), email [badwords.git@gmail.com](mailto:badwords.git@gmail.com), or support development on [Buy Me a Coffee](https://buymeacoffee.com/badwords).
