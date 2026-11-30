# Privacy Policy

`capstone-mcp` is an open-source, locally executed Model Context Protocol (MCP) server for PASCO Capstone automation, experiment file inspection, and physics data analysis.

## Data Processing & Local Execution

- **100% Local Operation**: All file inspection (`.cap`, `.csv`), numerical analysis, report generation, and PASCO Capstone UI/bridge automation run strictly on your local machine.
- **No External Telemetry or Analytics**: `capstone-mcp` does not collect, store, transmit, or share user data, experiment files, screenshots, or usage telemetry with external servers or third parties.
- **Loopback Communication Only**: Network communication is limited to local loopback (`127.0.0.1`) connections to your locally running PASCO Capstone Qt debug port (for live sensor polling when enabled) or the optional local HTTP MCP transport (`capstone-mcp-http`).
- **Explicit File Scope**: File reads, writes, and CSV exports only access paths explicitly requested by the connected MCP client and never overwrite existing files.

## Contact & Issues

If you have privacy or security questions, please open an issue at https://github.com/ji5zi5/pasco-capstone-mcp/issues.
