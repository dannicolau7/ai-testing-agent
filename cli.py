#!/usr/bin/env python3
"""
AI Testing Agent CLI
Command-line interface for the AI Testing Agent

Usage:
    python cli.py tier
    python cli.py analyze requirements.txt
    python cli.py generate requirements.txt --format html
    python cli.py run requirements.txt --api-key YOUR_KEY
"""

import argparse
import json
import re
import sys
import os
from pathlib import Path
from ai_testing_agent import AITestingAgent

# Import analytics for status command
try:
    from analytics import show_analytics_status, disable_telemetry as disable_analytics
    ANALYTICS_AVAILABLE = True
except ImportError:
    ANALYTICS_AVAILABLE = False

# Rich console (used by request command)
try:
    from rich.console import Console as _RichConsole
    console = _RichConsole()
except ImportError:
    console = None

# Version information
__version__ = "1.0.0"


def read_requirements_file(filepath: str) -> str:
    """Read requirements from file."""
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            return f.read()
    except FileNotFoundError:
        print(f"❌ Error: File '{filepath}' not found")
        sys.exit(1)
    except Exception as e:
        print(f"❌ Error reading file: {e}")
        sys.exit(1)


def cmd_usage(args):
    """Display current session usage statistics."""
    if args.no_telemetry:
        os.environ['AI_AGENT_TELEMETRY'] = 'false'

    agent = AITestingAgent(api_key=args.api_key)
    stats = agent.get_usage_stats()

    print("\n" + "="*70)
    print("📊 Session Usage Statistics")
    print("="*70)
    print(f"API calls:          {stats['api_calls']}")
    print(f"Tokens (in/out):    {stats['tokens_input']:,} / {stats['tokens_output']:,}")
    print(f"Total tokens:       {stats['total_tokens']:,}")
    print(f"Estimated cost:     {stats['cost_formatted']}")
    print(f"Endpoints processed:{stats['endpoints_processed']}")
    print(f"Tests generated:    {stats['tests_generated']}")
    print(f"Session duration:   {stats['session_duration_formatted']}")
    print("="*70 + "\n")


def cmd_analytics_status(args):
    """Display analytics configuration and status."""
    if not ANALYTICS_AVAILABLE:
        print("\n❌ Analytics module not available")
        print("   Make sure analytics.py is in the same directory\n")
        return

    from analytics import Analytics
    analytics = Analytics()
    status = analytics.get_status()

    print("\n" + "="*70)
    print("📊 Analytics Status")
    print("="*70)
    print(f"Status: {'✅ Enabled' if status['enabled'] else '❌ Disabled'}")
    print(f"Anonymous ID: {status['anonymous_id']}")

    print("\n📦 What we collect:")
    for item in status['data_collected']:
        print(f"  ✓ {item}")

    print("\n🔒 What we DON'T collect:")
    for item in status['data_not_collected']:
        print(f"  ✗ {item}")

    print("\n⚙️  Opt-out methods:")
    for method in status['opt_out_methods']:
        print(f"  • {method}")

    print("="*70 + "\n")


def cmd_analytics_disable(args):
    """Disable analytics/telemetry."""
    if not ANALYTICS_AVAILABLE:
        print("\n❌ Analytics module not available")
        return
    
    print("\n🔧 Disabling telemetry...")
    disable_analytics()
    print("\n✅ Telemetry has been disabled")
    print("   Analytics will not be collected in future sessions")
    print("   To re-enable, remove or edit: ~/.ai-testing-agent/config.json\n")




def cmd_analyze(args):
    """Analyze requirements and generate test cases."""
    # Disable telemetry if flag is set
    if args.no_telemetry:
        os.environ['AI_AGENT_TELEMETRY'] = 'false'
    
    print("🔍 Analyzing requirements...")
    
    requirements_text = read_requirements_file(args.requirements)
    agent = AITestingAgent(api_key=args.api_key)
    
    # Parse requirements
    requirements = agent.parse_requirements(requirements_text)
    
    # Generate test cases
    test_cases = agent.generate_test_cases()
    
    print(f"\n✅ Analysis complete!")
    print(f"   Features found: {len(requirements.get('features', []))}")
    print(f"   Test cases generated: {len(test_cases)}")


def cmd_generate(args):
    """Generate pytest code from requirements."""
    # Disable telemetry if flag is set
    if args.no_telemetry:
        os.environ['AI_AGENT_TELEMETRY'] = 'false'
    
    print("💻 Generating pytest code...")
    
    requirements_text = read_requirements_file(args.requirements)
    agent = AITestingAgent(api_key=args.api_key)
    
    # Parse and generate
    agent.parse_requirements(requirements_text)
    agent.generate_test_cases()
    pytest_files = agent.generate_pytest_code()
    
    print(f"\n✅ Generated {len(pytest_files)} pytest files")
    for file in pytest_files:
        print(f"   📄 {file}")


def _is_spec_file(path: str) -> bool:
    """
    Return True when the file looks like an OpenAPI / Swagger spec.

    Detects by file extension first, then by peeking at the first few
    hundred bytes for 'openapi:' or 'swagger:' keys.
    """
    p = Path(path)
    if p.suffix.lower() in (".yaml", ".yml", ".json") and p.exists():
        try:
            sample = p.read_text(encoding="utf-8", errors="ignore")[:500].lower()
            return "openapi:" in sample or "swagger:" in sample
        except OSError:
            pass
    return False


def cmd_run(args):
    """Run full autonomous testing workflow."""
    # Disable telemetry if flag is set
    if args.no_telemetry:
        os.environ['AI_AGENT_TELEMETRY'] = 'false'

    input_path = args.requirements
    agent = AITestingAgent(api_key=args.api_key)

    # ── OpenAPI / Swagger spec path ──────────────────────────────────────────
    force_spec = getattr(args, "spec", False)
    if force_spec or _is_spec_file(input_path):
        print(f"📄 OpenAPI spec detected — using spec ingestion mode")
        output_dir = getattr(args, "output", "./test_output")
        compliance_path = getattr(args, "compliance", None)
        result = agent.generate_from_spec(
            input_path,
            output_dir=output_dir,
            compliance_config=compliance_path,
        )
        print(f"\n✅ Generated {result['endpoint_count']} endpoint(s)")
        print(f"   Files   : {len(result['files_generated'])}")
        for f in result['files_generated']:
            print(f"            {f}")

        # --analyze: run the generated tests and diagnose failures
        if getattr(args, "analyze", False) and result["files_generated"]:
            agent.analyze_test_failures(result["files_generated"])
        return

    # ── Plain requirements / doc path ────────────────────────────────────────
    print("🚀 Running autonomous AI testing workflow...")

    requirements_text = read_requirements_file(input_path)

    # Run autonomous workflow
    result = agent.run_autonomous(requirements_text)
    
    if result['success']:
        print(f"\n✅ Workflow completed successfully!")
        print(f"   Test cases: {result['test_cases']}")
        print(f"   Tests passed: {result['results']['passed']}")
        print(f"   Report: {result['report']}")
        
        # Phase 2 Task A: Generate complete project structure
        if hasattr(args, 'output') and args.output:
            from project_generator import ProjectGenerator
            
            print(f"\n🏗️  Generating complete test project...")
            generator = ProjectGenerator(output_dir=args.output)
            
            # Create test files dict (using result data)
            test_files = {}
            if 'pytest_files' in result:
                for filename in result['pytest_files']:
                    # Read generated test file
                    filepath = Path(filename)
                    if filepath.exists():
                        test_files[filepath.name] = filepath.read_text()
            
            # If no test files found, create sample from test output
            if not test_files:
                # Use existing test_TC*.py files as templates
                test_output_dir = Path("./test_output")
                if test_output_dir.exists():
                    for test_file in test_output_dir.glob("test_TC*.py"):
                        test_files[test_file.name] = test_file.read_text()
            
            # Generate complete project
            generator.generate_complete_project(
                test_files=test_files,
                base_url="http://localhost:8000",
                auth_type="bearer"
            )
    else:
        print(f"\n❌ Workflow failed: {result['error']}")


def cmd_failures(args):
    """Run pytest on existing test files and AI-analyze any failures."""
    if args.no_telemetry:
        os.environ['AI_AGENT_TELEMETRY'] = 'false'

    agent = AITestingAgent(api_key=args.api_key)
    result = agent.analyze_test_failures(list(args.paths))

    if getattr(args, 'json_output', False):
        import json
        print(json.dumps({
            "exit_code": result["exit_code"],
            "passed": result["passed"],
            "failed": result["failed"],
            "analyses": result["analyses"],
        }, indent=2))
    else:
        # report was already printed inside analyze_test_failures
        exit_code = result["exit_code"]
        if exit_code not in (0, 5):
            sys.exit(exit_code)


def cmd_compliance_report(args):
    """Generate a compliance coverage report from a test output directory."""
    if args.no_telemetry:
        os.environ['AI_AGENT_TELEMETRY'] = 'false'

    try:
        from compliance import ComplianceConfig, ControlMapper, ComplianceReport, EndpointCoverage
    except ImportError:
        print("❌ compliance.py not found — run from the project root.")
        sys.exit(1)

    # Load config
    try:
        config = ComplianceConfig.load(args.compliance)
    except (FileNotFoundError, ValueError) as exc:
        print(f"❌ Could not load compliance config: {exc}")
        sys.exit(1)

    # Scan test directory for .py files and extract marked test names + paths
    test_dir = Path(args.test_dir)
    if not test_dir.exists():
        print(f"❌ Directory not found: {test_dir}")
        sys.exit(1)

    mapper = ControlMapper(config)
    coverage: list[EndpointCoverage] = []

    for py_file in sorted(test_dir.glob("test_*.py")):
        source = py_file.read_text()
        # Extract decorated function names grouped by endpoint path heuristic
        # (best-effort: use the filename stem as a tag proxy)
        tag = py_file.stem.replace("test_", "")
        # Find all test function names in the file
        test_names = [
            line.strip().split("def ")[1].split("(")[0]
            for line in source.splitlines()
            if line.strip().startswith("def test_")
        ]
        if not test_names:
            continue
        # Map controls by tag keyword
        controls = mapper.map(f"/{tag}", "GET", tags=[tag])
        control_ids = [c.id for c in controls]
        cov = EndpointCoverage(
            method="*",
            path=f"/{tag}",
            control_ids=control_ids,
            test_names=test_names,
        )
        coverage.append(cov)

    reporter = ComplianceReport()

    if args.format == 'markdown':
        report_text = reporter.generate_markdown(coverage, config)
    elif args.format == 'json':
        import json
        report_text = json.dumps(reporter.generate_json(coverage, config), indent=2)
    else:
        report_text = reporter.generate(coverage, config)

    if args.out:
        Path(args.out).write_text(report_text)
        print(f"✅ Compliance report written to {args.out}")
    else:
        print(report_text)


# ──────────────────────────────────────────────────────────────────────────────
# Request command (Postman replacement)
# ──────────────────────────────────────────────────────────────────────────────

def add_request_command(subparsers):
    """Register the 'request' sub-command with its full argument set."""
    request_parser = subparsers.add_parser(
        'request',
        help='Send an HTTP request (Postman replacement)',
        description=(
            'Send HTTP requests from the command line and optionally capture them\n'
            'as runnable pytest test files.\n\n'
            'Examples:\n'
            '  python cli.py request GET /api/users\n'
            '  python cli.py request POST /api/login \\\n'
            '    --body \'{"email":"test@test.com","password":"pass"}\'\n'
            '  python cli.py request GET /api/profile --auth bearer --token eyJ...\n'
            '  python cli.py request POST /api/login \\\n'
            '    --body \'{"email":"test@test.com","password":"pass"}\' \\\n'
            '    --save-as-test --test-name login_test'
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    request_parser.add_argument(
        'method',
        choices=['GET', 'POST', 'PUT', 'DELETE', 'PATCH'],
        nargs='?',
        help='HTTP method (not required in --interactive mode)',
    )

    request_parser.add_argument(
        'path',
        nargs='?',
        help='API path, e.g. /api/login (not required in --interactive mode)',
    )

    request_parser.add_argument(
        '--base-url',
        help='Base URL override (default: env_manager → BASE_URL env var → http://localhost:8000)',
        default=None,
    )

    request_parser.add_argument(
        '--body',
        help='Request body as a JSON string, e.g. \'{"key":"value"}\'',
        default=None,
    )

    request_parser.add_argument(
        '--headers',
        help='Extra headers as a JSON string, e.g. \'{"X-Custom":"value"}\'',
        default=None,
    )

    request_parser.add_argument(
        '--params',
        help='Query-string parameters as a JSON string, e.g. \'{"page":"1"}\'',
        default=None,
    )

    request_parser.add_argument(
        '--auth',
        choices=['bearer', 'apikey', 'basic', 'none'],
        help='Authentication type (default: none)',
        default='none',
    )

    request_parser.add_argument(
        '--token',
        help=(
            'Token / API key to use with --auth.\n'
            '  bearer : JWT or opaque token\n'
            '  apikey : raw key value\n'
            '  basic  : "username:password" (colon-separated)'
        ),
        default=None,
    )

    request_parser.add_argument(
        '--timeout',
        help='Request timeout in seconds (default: 30)',
        type=int,
        default=30,
    )

    request_parser.add_argument(
        '--save-as-test',
        action='store_true',
        help='Save this request/response as a pytest test file',
    )

    request_parser.add_argument(
        '--test-name',
        help='Function name for the saved test (default: manual_request)',
        default='manual_request',
    )

    request_parser.add_argument(
        '--output',
        help='Directory to save generated test file (default: ./test_output)',
        default='./test_output',
    )

    request_parser.add_argument(
        '--env',
        help='Named environment to load base URL from (default: dev)',
        default='dev',
    )

    request_parser.add_argument(
        '--show-request',
        action='store_true',
        help='Print the full request panel before sending',
    )

    request_parser.add_argument(
        '--curl',
        action='store_true',
        help='Print the equivalent curl command and exit',
    )

    request_parser.add_argument(
        '--repeat',
        help='Send N times and show latency stats (benchmark mode)',
        type=int,
        default=None,
        metavar='N',
    )

    request_parser.add_argument(
        '--retry',
        help='Retry up to N times on network errors or 5xx responses',
        type=int,
        default=0,
        metavar='N',
    )

    request_parser.add_argument(
        '--save-to-collection',
        help='Save this request to a collection with the given name',
        default=None,
        metavar='NAME',
    )

    request_parser.add_argument(
        '--collection-file',
        help='Path to collection JSON file (default: ./requests_collection.json)',
        default='./requests_collection.json',
    )

    request_parser.add_argument(
        '--interactive',
        action='store_true',
        help='Launch interactive REPL request builder (ignores method/path args)',
    )

    request_parser.add_argument(
        '--analyze',
        action='store_true',
        help='Analyze the response and print assertion suggestions after sending',
    )

    request_parser.set_defaults(func=handle_request_command)


def handle_request_command(args):
    """Handle the 'request' sub-command end-to-end."""
    try:
        from rich.console import Console as _C
        _console = _C()
    except ImportError:
        class _FallbackConsole:
            def print(self, msg, **_):
                import re as _re
                print(_re.sub(r'\[/?[^\]]+\]', '', str(msg)))
        _console = _FallbackConsole()

    try:
        from request_runner import RequestRunner
    except ImportError:
        _console.print("[red]❌ request_runner.py not found.[/red]")
        return

    # --interactive: enter REPL mode and return immediately
    if getattr(args, 'interactive', False):
        runner = RequestRunner(base_url=getattr(args, 'base_url', None), env=getattr(args, 'env', 'dev'))
        runner.interactive_mode(output_path=getattr(args, 'output', './test_output'))
        return

    # method and path are required for non-interactive mode
    if not args.method or not args.path:
        _console.print("[red]❌ method and path are required. Use --interactive for REPL mode.[/red]")
        _console.print("   Example: python cli.py request GET /api/users")
        _console.print("   REPL:    python cli.py request --interactive")
        return

    # Parse JSON args
    body = None
    if args.body:
        try:
            body = json.loads(args.body)
        except json.JSONDecodeError as exc:
            _console.print(f"[red]❌ Invalid JSON in --body: {exc}[/red]")
            return

    headers = None
    if args.headers:
        try:
            headers = json.loads(args.headers)
        except json.JSONDecodeError as exc:
            _console.print(f"[red]❌ Invalid JSON in --headers: {exc}[/red]")
            return

    params = None
    if args.params:
        try:
            params = json.loads(args.params)
        except json.JSONDecodeError as exc:
            _console.print(f"[red]❌ Invalid JSON in --params: {exc}[/red]")
            return

    auth = None
    if args.auth != 'none':
        auth = {'type': args.auth, 'token': args.token}

    runner = RequestRunner(base_url=args.base_url, env=args.env)

    # Correct URL for display
    _display_url = (
        args.path
        if args.path.startswith("http://") or args.path.startswith("https://")
        else f"{runner.base_url}{args.path if args.path.startswith('/') else '/' + args.path}"
    )

    # --curl: print curl command and exit
    if args.curl:
        curl_cmd = runner.to_curl(
            method=args.method, path=args.path,
            headers=headers, body=body, params=params, auth=auth,
        )
        _console.print("\n[yellow]curl command:[/yellow]")
        _console.print(curl_cmd)
        _console.print()
        return

    # --show-request: display request panel before sending
    if args.show_request:
        runner.display_request(
            method=args.method, path=args.path,
            headers=headers, body=body, params=params, auth=auth,
        )

    _console.print(f"\n[cyan]→ {args.method}  {_display_url}[/cyan]")
    if auth:
        _console.print(f"[dim]  Auth: {args.auth}[/dim]")
    if body:
        _console.print(f"[dim]  Body: {str(body)[:120]}[/dim]")

    # --repeat: benchmark mode
    if args.repeat:
        runner.run_benchmark(
            method=args.method, path=args.path, n=args.repeat,
            headers=headers, body=body, params=params, auth=auth,
            timeout=args.timeout,
        )
        return

    # Send (with optional retry)
    try:
        if args.retry > 0:
            response = runner.retry_send(
                method=args.method, path=args.path,
                headers=headers, body=body, params=params, auth=auth,
                timeout=args.timeout, retries=args.retry,
            )
        else:
            response = runner.send(
                method=args.method, path=args.path,
                headers=headers, body=body, params=params, auth=auth,
                timeout=args.timeout,
            )
    except Exception:
        return

    runner.display_response(response)

    # --analyze: run pattern-based response analysis
    if getattr(args, 'analyze', False):
        runner.analyze_response(response, method=args.method, path=args.path)

    # --save-as-test
    if args.save_as_test:
        runner.save_as_test(
            response=response, test_name=args.test_name,
            output_path=args.output, method=args.method, path=args.path,
            body=body, headers=headers, params=params,
        )

    # --save-to-collection
    if args.save_to_collection:
        runner.save_collection(
            name=args.save_to_collection,
            method=args.method, path=args.path,
            headers=headers, body=body, params=params, auth=auth,
            collection_file=args.collection_file,
        )

def cmd_report(args):
    """Generate report from existing test results."""
    # Disable telemetry if flag is set
    if args.no_telemetry:
        os.environ['AI_AGENT_TELEMETRY'] = 'false'
    
    print(f"📋 Generating {args.format} report...")
    
    requirements_text = read_requirements_file(args.requirements)
    agent = AITestingAgent(api_key=args.api_key)
    
    # Run workflow and generate report
    agent.run_autonomous(requirements_text)
    report_path = agent.generate_report(format=args.format)
    
    print(f"\n✅ Report generated: {report_path}")


def cmd_env(args):
    """Handle the 'env' sub-command for environment management."""
    from env_manager import EnvManager
    mgr = EnvManager()

    action = args.env_action

    if action == 'list':
        envs = mgr.list_envs()
        if not envs:
            print("No environments found. Create one with: python cli.py env create <name> <url>")
        else:
            active = mgr.get_active_env()
            active_name = active.get('name', '').lower() if active else ''
            print("\nAvailable environments:")
            for name in sorted(envs):
                marker = " ← active" if name.lower() == active_name else ""
                print(f"  {name}{marker}")
            print()

    elif action == 'create':
        variables = {}
        if getattr(args, 'vars', None):
            try:
                variables = json.loads(args.vars)
            except json.JSONDecodeError as e:
                print(f"❌ Invalid JSON in --vars: {e}")
                return
        mgr.create_env(args.name, args.url, variables)

    elif action == 'use':
        mgr.use_env(args.name)

    elif action == 'show':
        mgr.show_env(getattr(args, 'name', None))

    elif action == 'set':
        mgr.set_variable(args.key, args.value, env_name=getattr(args, 'name', None))

    elif action == 'delete':
        mgr.delete_env(args.name, force=getattr(args, 'force', False))

    elif action == 'export':
        mgr.export_env(args.name, args.output)

    elif action == 'import':
        mgr.import_env(args.file, name=getattr(args, 'name', None))

    elif action == 'init':
        mgr.create_default_envs()
        print("\n✅ Default environments created. Switch with: python cli.py env use dev")

    else:
        print("Usage: python cli.py env <list|create|use|show|set|delete|export|import|init>")


def cmd_test_data(args):
    """Handle the 'test-data' sub-command."""
    from data_manager import DataManager
    dm = DataManager()

    if args.td_action == 'example':
        filepath = getattr(args, 'output', 'test_data_example.yaml')
        dm.generate_example_yaml(filepath)
        print(f"\n✅ Example test data written to: {filepath}")
        print("   Edit it with your real credentials, then run:")
        print(f"   python cli.py test-data validate {filepath}")

    elif args.td_action == 'validate':
        data = dm.load(args.file)
        warnings_list = dm.validate(data)
        if warnings_list:
            print(f"\n⚠️  {len(warnings_list)} warning(s):")
            for w in warnings_list:
                print(f"   - {w}")
        else:
            print(f"\n✅ {args.file} is valid — no warnings found")
        print(f"   Sections: {', '.join(data.keys())}")

    elif args.td_action == 'init':
        data = dm.load('wizard')
        # Optionally generate conftest after wizard
        gen = input("\nGenerate conftest.py from this data? [Y/n]: ").strip().lower()
        if gen in ('', 'y', 'yes'):
            out_dir = input("Output directory [.]: ").strip() or '.'
            conftest_path = f"{out_dir}/conftest.py"
            dm.generate_conftest(conftest_path)

    else:
        print("Usage: python cli.py test-data <init|example|validate>")


def add_collection_command(subparsers):
    """Register the 'collection' sub-command."""
    col_parser = subparsers.add_parser(
        'collection',
        help='Manage saved request collections (like Postman collections)',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            'Save, list, and replay named HTTP requests.\n\n'
            'Examples:\n'
            '  python cli.py request GET /api/users --save-to-collection get_users\n'
            '  python cli.py collection list\n'
            '  python cli.py collection run get_users\n'
        ),
    )
    col_sub = col_parser.add_subparsers(dest='col_action', help='Action')

    list_p = col_sub.add_parser('list', help='List all saved requests')
    list_p.add_argument('--collection-file', default='./requests_collection.json')

    run_p = col_sub.add_parser('run', help='Replay a saved request')
    run_p.add_argument('name', help='Name of the saved request')
    run_p.add_argument('--collection-file', default='./requests_collection.json')
    run_p.add_argument('--timeout', type=int, default=30)
    run_p.add_argument('--save-as-test', action='store_true')
    run_p.add_argument('--test-name', default=None)
    run_p.add_argument('--output', default='./test_output')

    col_parser.set_defaults(func=handle_collection_command)


def handle_collection_command(args):
    """Handle the 'collection' sub-command."""
    try:
        from rich.console import Console as _C
        _console = _C()
    except ImportError:
        class _FallbackConsole:
            def print(self, msg, **_):
                import re as _re
                print(_re.sub(r'\[/?[^\]]+\]', '', str(msg)))
        _console = _FallbackConsole()

    try:
        from request_runner import RequestRunner
    except ImportError:
        _console.print("[red]❌ request_runner.py not found.[/red]")
        return

    runner = RequestRunner()
    col_action = getattr(args, 'col_action', None)

    if col_action == 'list' or col_action is None:
        runner.list_collection(collection_file=args.collection_file)

    elif col_action == 'run':
        response = runner.run_collection_request(
            name=args.name,
            collection_file=args.collection_file,
            timeout=args.timeout,
        )
        if response is not None:
            runner.display_response(response)
            if args.save_as_test:
                test_name = args.test_name or args.name.replace('-', '_').replace(' ', '_')
                runner.save_as_test(
                    response=response,
                    test_name=test_name,
                    output_path=args.output,
                )
    else:
        _console.print(f"[red]Unknown collection action: {col_action}[/red]")


def cmd_chains(args):
    """Detect and generate multi-endpoint chain tests from an OpenAPI spec."""
    if args.no_telemetry:
        os.environ['AI_AGENT_TELEMETRY'] = 'false'

    from pathlib import Path
    from spec_ingestion import SpecIngestion
    from chain_detector import ChainDetector
    from chain_test_generator import ChainTestGenerator

    spec_path = args.spec
    if not Path(spec_path).exists():
        print(f"❌ Error: File '{spec_path}' not found")
        sys.exit(1)

    ingestion = SpecIngestion()
    try:
        spec = ingestion.load(spec_path)
    except Exception as exc:
        print(f"❌ Failed to load spec: {exc}")
        sys.exit(1)

    base_url = ingestion.get_base_url(spec)
    title = spec.get('info', {}).get('title', 'API')
    endpoints = ingestion.extract_endpoints(spec)

    print(f"\n📄 {title}")
    print(f"   {len(endpoints)} endpoints | Base URL: {base_url or '(not specified)'}")

    detector = ChainDetector()
    chains = detector.detect_chains(endpoints)

    if not chains:
        print("\n⚠️  No chains detected.")
        print("   Chains require response schemas with id or token fields.")
        print("   Ensure your spec includes $ref schemas with properties.")
        return

    print(f"\n🔗 {len(chains)} chain(s) detected:\n")
    for chain in chains:
        print(f"  [{chain.chain_type.upper()}] {chain.name}")
        print(f"   {chain.description}")
        for i, step in enumerate(chain.steps, 1):
            captures = ''
            if step.captures:
                captures = '  (captures: ' + ', '.join(
                    f'{k} → {v}' for k, v in step.captures.items()
                ) + ')'
            print(f"     {i}. {step.endpoint.method} {step.endpoint.path}{captures}")
        print()

    if getattr(args, 'list', False):
        return

    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    generator = ChainTestGenerator()
    code = generator.generate_chain_file(chains, base_url=base_url, spec_title=title)

    output_file = output_dir / 'test_chains.py'
    output_file.write_text(code, encoding='utf-8')

    print(f"✅ Written → {output_file}")
    print(f"   Run with: pytest {output_file} -v")


def cmd_audit(args):
    """Application audit: do the frontend, backend, API spec and database agree?"""
    import app_audit

    if not Path(args.path).is_dir():
        print(f"❌ Not a directory: {args.path}")
        sys.exit(2)
    requirements = None
    if args.requirements:
        import traceability

        try:
            requirements = traceability.extract_requirements(Path(args.requirements).read_text(encoding='utf-8'))
        except OSError as exc:
            print(f"❌ Cannot read requirements file: {exc}")
            sys.exit(2)
        if not requirements:
            print("❌ No requirement ids found. A requirement line starts with an id such as REQ-12 or US-7.")
            sys.exit(2)
    links, notes = None, []
    if args.links:
        import requirement_links

        if requirements is None:
            print("❌ --links needs --requirements.")
            sys.exit(2)
        try:
            loaded, notes = requirement_links.load(Path(args.links).read_text(encoding='utf-8'))
        except OSError as exc:
            print(f"❌ Cannot read links file: {exc}")
            sys.exit(2)
        links = requirement_links.as_overrides(loaded)
        waiting = len(loaded) - len(links)
        if waiting:
            notes.append(f"{waiting} proposed link(s) are not confirmed and were not used")
    policy = None
    if args.permissions:
        import permissions

        try:
            policy = permissions.load(Path(args.permissions).read_text(encoding='utf-8'))
        except OSError as exc:
            print(f"❌ Cannot read permissions file: {exc}")
            sys.exit(2)
    report = app_audit.audit(app_audit.build_model(args.path), requirements, links, notes, policy)
    ok, markdown = report.ok, app_audit.render_markdown(report)
    if args.tests_out:
        import finding_tests

        text, count, untested = finding_tests.generate(report.findings)
        Path(args.tests_out).write_text(text, encoding='utf-8')
        print(f"{count} test(s) written from the findings → {args.tests_out}; "
              f"{len(untested)} finding(s) cannot be settled by a request.", file=sys.stderr)
        print("Run them against a TEST environment only. A failing test means the fault is real.", file=sys.stderr)
    if args.baseline or args.save:
        import audit_diff

        if args.baseline:
            # Compare before saving, so --baseline and --save may name the same file.
            try:
                change = audit_diff.compare(report, audit_diff.load(Path(args.baseline).read_text(encoding='utf-8')))
            except (OSError, audit_diff.BaselineError) as exc:
                print(f"❌ Cannot use the baseline: {exc}")
                sys.exit(2)
            ok, markdown = change.ok, audit_diff.render_markdown(change)
        if args.save:
            Path(args.save).write_text(audit_diff.to_json(report), encoding='utf-8')
    if args.output:
        Path(args.output).write_text(markdown, encoding='utf-8')
        print(f"Report → {args.output}")
    else:
        print(markdown)
    sys.exit(0 if ok else 1)


def cmd_full_report(args):
    """One report from every check that can be run with what was given."""
    import app_audit
    import full_report

    if not Path(args.path).is_dir():
        print(f"❌ Not a directory: {args.path}")
        sys.exit(2)
    requirements = policy = links = trace = validation = browser = None
    notes = []
    if args.requirements:
        import traceability

        try:
            requirements = traceability.extract_requirements(Path(args.requirements).read_text(encoding='utf-8'))
        except OSError as exc:
            print(f"❌ Cannot read requirements file: {exc}")
            sys.exit(2)
        if not requirements:
            print("❌ No requirement ids found. A requirement line starts with an id such as REQ-12 or US-7.")
            sys.exit(2)
    if args.links:
        import requirement_links

        if requirements is None:
            print("❌ --links needs --requirements.")
            sys.exit(2)
        try:
            loaded, notes = requirement_links.load(Path(args.links).read_text(encoding='utf-8'))
        except OSError as exc:
            print(f"❌ Cannot read links file: {exc}")
            sys.exit(2)
        links = requirement_links.as_overrides(loaded)
        if len(loaded) - len(links):
            notes.append(f"{len(loaded) - len(links)} proposed link(s) are not confirmed and were not used")
    if args.permissions:
        import permissions

        try:
            policy = permissions.load(Path(args.permissions).read_text(encoding='utf-8'))
        except OSError as exc:
            print(f"❌ Cannot read permissions file: {exc}")
            sys.exit(2)
    model = app_audit.build_model(args.path)
    audit_report = app_audit.audit(model, requirements, links, notes, policy)
    if requirements is not None and args.tests:
        import traceability

        trace = traceability.build_report(requirements, traceability.scan_tests(args.tests))
    if args.tests and args.validate:
        import validation as validation_module

        print("Running the tests twice to see whether each can fail...", flush=True)
        validation = validation_module.validate_tests(args.tests, timeout=args.timeout)
    if args.url:
        import browser_audit

        headers = {}
        for item in args.header or []:
            name, sep, value = item.partition(":")
            if not sep or not name.strip():
                print(f"❌ --header must look like 'Name: value', got: {item[:40]}")
                sys.exit(2)
            headers[name.strip()] = value.strip()
        try:
            print(f"Opening {args.url} in a browser...", flush=True)
            browser = browser_audit.report(
                browser_audit.browse(args.url, max_pages=args.max_pages, click=args.click, headers=headers), model)
        except browser_audit.BrowserUnavailable as exc:
            print(f"❌ {exc}")
            sys.exit(2)
    report = full_report.build(args.path, audit_report, browser, trace, validation,
                               requirements_given=requirements is not None, tests_given=bool(args.tests),
                               url=args.url or "")
    markdown = full_report.render_markdown(report)
    if args.html:
        Path(args.html).write_text(full_report.to_html(markdown, f"Application audit report: {report.app_name}"),
                                   encoding='utf-8')
        print(f"HTML report → {args.html}")
    if args.output:
        Path(args.output).write_text(markdown, encoding='utf-8')
        print(f"Report → {args.output}")
    elif not args.html:
        print(markdown)
    sys.exit(0 if report.ok else 1)


def cmd_agent(args):
    """Run every stage the inputs allow, test the audit's own suspicions, and say what was not done."""
    import agent
    import model_backend

    if not Path(args.path).is_dir():
        print(f"❌ Not a directory: {args.path}")
        sys.exit(2)
    cfg = agent.Config(path=args.path, url=args.url or "", authorization=args.authorization or "", spec=args.spec or "",
                       memory=args.memory or "",
                       allow_writes=args.allow_writes, browse=not args.no_browser, validate=args.validate)
    if args.requirements:
        import traceability

        try:
            cfg.requirements = traceability.extract_requirements(Path(args.requirements).read_text(encoding='utf-8'))
        except OSError as exc:
            print(f"❌ Cannot read requirements file: {exc}")
            sys.exit(2)
        if not cfg.requirements:
            print("❌ No requirement ids found. A requirement line starts with an id such as REQ-12 or US-7.")
            sys.exit(2)
    if args.links:
        import requirement_links

        if cfg.requirements is None:
            print("❌ --links needs --requirements.")
            sys.exit(2)
        try:
            loaded, cfg.link_notes = requirement_links.load(Path(args.links).read_text(encoding='utf-8'))
        except OSError as exc:
            print(f"❌ Cannot read links file: {exc}")
            sys.exit(2)
        cfg.links = requirement_links.as_overrides(loaded)
        if len(loaded) - len(cfg.links):
            cfg.link_notes.append(f"{len(loaded) - len(cfg.links)} proposed link(s) are not confirmed and were not used")
    if args.permissions:
        import permissions

        try:
            cfg.policy = permissions.load(Path(args.permissions).read_text(encoding='utf-8'))
        except OSError as exc:
            print(f"❌ Cannot read permissions file: {exc}")
            sys.exit(2)
    if args.journeys:
        import journeys

        try:
            cfg.journeys, cfg.journey_problems = journeys.load(Path(args.journeys).read_text(encoding='utf-8'))
        except OSError as exc:
            print(f"❌ Cannot read journeys file: {exc}")
            sys.exit(2)
    for item in args.header or []:
        name, sep, value = item.partition(":")
        if not sep or not name.strip():
            print(f"❌ --header must look like 'Name: value', got: {item[:40]}")
            sys.exit(2)
        cfg.headers[name.strip()] = value.strip()
    if args.sign_in:
        import sign_in

        try:
            cfg.sign_in, cfg.sign_in_problems = sign_in.load(Path(args.sign_in).read_text(encoding='utf-8'))
        except OSError as exc:
            print(f"❌ Cannot read sign-in file: {exc}")
            sys.exit(2)
        if not cfg.sign_in:
            print("❌ The sign-in file cannot be used: " + "; ".join(cfg.sign_in_problems))
            sys.exit(2)
    if args.tests:
        cfg.tests = args.tests
    if not args.no_model:
        cfg.backend = model_backend.resolve(args.api_key)
    if cfg.backend is not None and cfg.requirements is not None:
        print(f"Asking {cfg.backend.describe()} which route each requirement is about. It is sent requirement "
              "text with route and handler names; no source code.", flush=True)
    try:
        result = agent.run(cfg)
    except agent.Refused as exc:
        print(f"❌ {exc}")
        sys.exit(2)
    for step in result.steps:
        print(f"  [{step.status}] {step.name}: {step.detail}")
    if args.out_dir:
        written = agent.write_outputs(result, Path(args.out_dir))
        print(f"Written to {args.out_dir}/: {', '.join(written)}")
    else:
        print(agent.render_markdown(result))
    sys.exit(0 if result.ok else 1)


def cmd_automate(args):
    """Write an automated test suite for the backend and the frontend, to keep and run on every change."""
    import agent
    import app_audit
    import automation

    if not Path(args.path).is_dir():
        print(f"❌ Not a directory: {args.path}")
        sys.exit(2)
    out_dir = Path(args.output)
    if out_dir.exists() and any(out_dir.iterdir()) and not args.force:
        print(f"❌ {out_dir} exists and is not empty. Choose another folder, or pass --force to write over it.")
        sys.exit(2)
    url = args.url or ""
    if url:
        try:
            agent.check_environment(url, args.authorization or "")
        except agent.Refused as exc:
            print(f"❌ {exc}")
            sys.exit(2)
    model = app_audit.build_model(args.path)
    reachable = bool(url) and agent._reachable(url) is None
    if url and not reachable:
        print(f"  Nothing answered at {url}: only what the source and a spec file give will be written.")
    spec, origin = agent.find_spec(args.spec or "", args.path, model, url if reachable else "")
    print(f"  API spec: {origin if spec is not None else (origin or 'none found')}")

    sign_in_text, headers = "", {}
    if args.sign_in:
        import sign_in

        try:
            sign_in_text = Path(args.sign_in).read_text(encoding='utf-8')
        except OSError as exc:
            print(f"❌ Cannot read sign-in file: {exc}")
            sys.exit(2)
        roles, problems = sign_in.load(sign_in_text)
        if not roles:
            print("❌ The sign-in file cannot be used: " + "; ".join(problems))
            sys.exit(2)
        if reachable:
            done = sign_in.sign_in(roles, url)
            headers = done.headers_for("user")
            print("  " + sign_in.describe(done))

    journeys_list = None
    if args.journeys:
        import journeys

        try:
            journeys_list, problems = journeys.load(Path(args.journeys).read_text(encoding='utf-8'))
        except OSError as exc:
            print(f"❌ Cannot read journeys file: {exc}")
            sys.exit(2)
        for problem in problems:
            print(f"  journeys file: {problem}")

    observation, why = None, ""
    if not url:
        why = "no address of a running test environment was given (--url), so no page was opened."
    elif not reachable:
        why = "nothing answered at the address, so no page was opened."
    elif args.no_browser:
        why = "turned off (--no-browser)."
    else:
        import browser_audit

        try:
            print(f"  Opening {url} in a browser to find its pages...", flush=True)
            observation = browser_audit.browse(url, max_pages=args.max_pages, headers=headers)
        except browser_audit.BrowserUnavailable as exc:
            why = str(exc)
        except Exception as exc:  # noqa: BLE001 - a browser can fail in many ways; say so and go on
            why = f"the browser failed: {type(exc).__name__}: {str(exc)[:120]}"

    suite = automation.generate(model, spec, origin, observation, journeys_list, sign_in_text,
                                app_name=Path(args.path).resolve().name, why_no_browser=why)
    written = automation.write(suite, out_dir)
    print(f"Suite → {out_dir}/ ({len(written)} files)")
    print(f"  backend: {suite.api_tests} tests for {suite.operations} operations")
    print(f"  frontend: {suite.pages} page tests, {suite.journeys} journey tests")
    for note in suite.not_written:
        print(f"  not written: {note}")
    print(f"Run it against a TEST environment only:  AUTOMATION_BASE_URL={url or 'http://localhost:8000'} "
          f"pytest {out_dir} -rs")
    sys.exit(0)


def cmd_browse(args):
    """Open the running application in a browser and report what its pages do."""
    import app_audit
    import browser_audit

    headers = {}
    for item in args.header or []:
        name, sep, value = item.partition(":")
        if not sep or not name.strip():
            print(f"❌ --header must look like 'Name: value', got: {item[:40]}")
            sys.exit(2)
        headers[name.strip()] = value.strip()
    model = None
    if args.source:
        if not Path(args.source).is_dir():
            print(f"❌ Not a directory: {args.source}")
            sys.exit(2)
        model = app_audit.build_model(args.source)
    try:
        seen = browser_audit.browse(args.url, max_pages=args.max_pages, click=args.click, headers=headers)
    except browser_audit.BrowserUnavailable as exc:
        print(f"❌ {exc}")
        sys.exit(2)
    result = browser_audit.report(seen, model)
    markdown = browser_audit.render_markdown(result)
    if args.output:
        Path(args.output).write_text(markdown, encoding='utf-8')
        print(f"Report → {args.output}")
    else:
        print(markdown)
    sys.exit(0 if result.ok else 1)


def cmd_journey(args):
    """Carry out requirements in the page and check the backend agrees."""
    import browser_audit
    import journeys

    try:
        loaded, problems = journeys.load(Path(args.file).read_text(encoding='utf-8'))
    except OSError as exc:
        print(f"❌ Cannot read journeys file: {exc}")
        sys.exit(2)
    if not loaded:
        for problem in problems or ["the file has no journeys"]:
            print(f"❌ {problem}")
        sys.exit(2)
    headers = {}
    for item in args.header or []:
        name, sep, value = item.partition(":")
        if not sep or not name.strip():
            print(f"❌ --header must look like 'Name: value', got: {item[:40]}")
            sys.exit(2)
        headers[name.strip()] = value.strip()
    try:
        results = journeys.run(loaded, args.url, headers)
    except browser_audit.BrowserUnavailable as exc:
        print(f"❌ {exc}")
        sys.exit(2)
    markdown = journeys.render_markdown(results, problems, args.url)
    if args.output:
        Path(args.output).write_text(markdown, encoding='utf-8')
        print(f"Report → {args.output}")
    else:
        print(markdown)
    sys.exit(1 if problems or any(r.outcome != "passed" for r in results) else 0)


def cmd_link(args):
    """Ask a model to propose which code each requirement is about, for a person to confirm."""
    import app_audit
    import model_backend
    import requirement_links
    import traceability

    backend = model_backend.resolve(args.api_key)
    if backend is None:
        print("❌ No model is configured. Set ATA_MODEL_URL for a local model (free), for example\n"
              "   ATA_MODEL_URL=http://localhost:11434/v1 ATA_MODEL_NAME=llama3.2\n"
              "   or set ANTHROPIC_API_KEY. `audit --requirements` works without a model for\n"
              "   requirements that name their route.")
        sys.exit(2)
    if not Path(args.path).is_dir():
        print(f"❌ Not a directory: {args.path}")
        sys.exit(2)
    try:
        requirements = traceability.extract_requirements(Path(args.requirements).read_text(encoding='utf-8'))
    except OSError as exc:
        print(f"❌ Cannot read requirements file: {exc}")
        sys.exit(2)
    if not requirements:
        print("❌ No requirement ids found. A requirement line starts with an id such as REQ-12 or US-7.")
        sys.exit(2)
    model = app_audit.build_model(args.path)
    print(f"Asking {backend.describe()} about {len(requirements)} requirement(s). "
          "It is sent each requirement with route and handler names; no source code.")
    try:
        links = requirement_links.propose(
            requirements, model, backend,
            progress=lambda i, n, req_id: print(f"  {i}/{n} {req_id}", flush=True))
    except model_backend.ModelError as exc:
        print(f"❌ {exc}")
        sys.exit(2)
    Path(args.output).write_text(requirement_links.dump(links, backend.describe()), encoding='utf-8')
    linked = len([x for x in links if x.routes or x.checks])
    print(f"Proposed links for {linked} of {len(links)} requirement(s) → {args.output}")
    print("Nothing is used until you confirm it: open the file and set `confirmed: true` on the right ones.")


def cmd_draft_journeys(args):
    """Ask a model to draft a journey for each requirement, for a person to confirm."""
    import app_audit
    import browser_audit
    import journey_drafts
    import model_backend
    import traceability

    backend = model_backend.resolve(args.api_key)
    if backend is None:
        print("❌ No model is configured. Set ATA_MODEL_URL for a local model (free), for example\n"
              "   ATA_MODEL_URL=http://localhost:11434/v1 ATA_MODEL_NAME=llama3.2\n"
              "   or set ANTHROPIC_API_KEY. Journeys can always be written by hand: see docs/automation.md.")
        sys.exit(2)
    if not Path(args.path).is_dir():
        print(f"❌ Not a directory: {args.path}")
        sys.exit(2)
    try:
        requirements = traceability.extract_requirements(Path(args.requirements).read_text(encoding='utf-8'))
    except OSError as exc:
        print(f"❌ Cannot read requirements file: {exc}")
        sys.exit(2)
    if not requirements:
        print("❌ No requirement ids found. A requirement line starts with an id such as REQ-12 or US-7.")
        sys.exit(2)
    if Path(args.output).exists() and not args.force:
        print(f"❌ {args.output} already exists and may hold journeys someone has read and confirmed.\n"
              "   Choose another file with -o, or pass --force to replace it.")
        sys.exit(2)
    headers = {}
    for item in args.header or []:
        name, sep, value = item.partition(":")
        if not sep or not name.strip():
            print(f"❌ --header must look like 'Name: value', got: {item[:40]}")
            sys.exit(2)
        headers[name.strip()] = value.strip()
    print(f"Opening {args.url} in a browser to list its pages, fields and buttons. Nothing is typed or clicked.",
          flush=True)
    left = {}
    try:
        pages = journey_drafts.survey(args.url, extra_paths=args.page, max_pages=args.max_pages, headers=headers,
                                      report=left)
    except browser_audit.BrowserUnavailable as exc:
        print(f"❌ {exc}")
        sys.exit(2)
    with_buttons = [p for p in pages if p.buttons]
    print(f"  {len(pages)} page(s) opened, {len(with_buttons)} with something to press.")
    if left.get("not_opened"):
        print(f"  {left['not_opened']} more page(s) were not opened: the limit is {args.max_pages}. "
              "Raise it with --max-pages, or name a page with --page.")
    if left.get("links_skipped"):
        print(f"  {left['links_skipped']} link(s) that look like signing out or deleting, or carry a token, were not followed.")
    if not pages:
        print(f"❌ {args.url} could not be opened: it did not answer, or did not answer with a page.")
        sys.exit(2)
    if not with_buttons:
        print("❌ No page with a button was found, so there is nothing to draft a journey from.\n"
              "   If the pages need sign-in, pass --header 'Cookie: ...'. For a page no link leads to, pass --page /path.")
        sys.exit(2)
    model = app_audit.build_model(args.path)
    print(f"Asking {backend.describe()} about {len(requirements)} requirement(s). It is sent each requirement with "
          "page addresses and headings, field and button labels, and route names; no source code and no page text.")
    try:
        drafts = journey_drafts.propose(
            requirements, pages, model, backend,
            progress=lambda i, n, req_id: print(f"  {i}/{n} {req_id}", flush=True))
    except model_backend.ModelError as exc:
        print(f"❌ {exc}")
        sys.exit(2)
    Path(args.output).write_text(journey_drafts.dump(drafts, backend.describe(), args.url), encoding='utf-8')
    done = [d for d in drafts if d.drafted]
    print(f"Drafted {len(done)} of {len(drafts)} journey(s) → {args.output}")
    for d in drafts:
        if not d.drafted:
            print(f"  {d.id}: no draft, {d.why_not}")
    print("Nothing is run until you confirm it: read each journey and its notes, then set `confirmed: true`.")


def _headers_from(args):
    headers = {}
    for item in args.header or []:
        name, sep, value = item.partition(":")
        if not sep or not name.strip():
            print(f"❌ --header must look like 'Name: value', got: {item[:40]}")
            sys.exit(2)
        headers[name.strip()] = value.strip()
    return headers


def cmd_ticket(args):
    """Turn a pasted bug report or feature request into requirements and draft journeys."""
    import app_audit
    import browser_audit
    import journey_drafts
    import model_backend
    import ticket_intake

    try:
        raw = sys.stdin.buffer.read() if args.ticket == '-' else Path(args.ticket).read_bytes()
        text = raw.decode('utf-8', errors='replace')
    except OSError as exc:
        print(f"❌ Cannot read the ticket: {exc}")
        sys.exit(2)
    if args.app and not Path(args.app).is_dir():
        print(f"❌ Not a directory: {args.app}")
        sys.exit(2)
    headers = _headers_from(args)
    out = Path(args.output)
    if out.exists() and not out.is_dir():
        print(f"❌ --output is a folder to write the files into, and {out} is a file.")
        sys.exit(2)
    if args.url and not args.url.startswith(("http://", "https://")):
        print(f"❌ --url must start with http:// or https://, got: {args.url[:60]}")
        sys.exit(2)
    backend = None if args.no_model else model_backend.resolve(args.api_key)
    if backend is not None:
        print(f"Using {backend.describe()}. It is sent the ticket's text, with likely secrets removed. "
              "Pass --no-model to send nothing.", flush=True)
    try:
        intake = ticket_intake.read(text, backend, given_id=args.id or "", kind=args.kind or "")
    except ticket_intake.IntakeError as exc:
        print(f"❌ {exc}")
        sys.exit(2)
    except model_backend.ModelError as exc:
        print(f"❌ {exc}")
        sys.exit(2)

    if intake.id_is_fallback:
        # The ticket names no id. Take the first TKT number this folder does not use for another ticket.
        for number in range(1, 1000):
            intake.id = f"TKT-{number}"
            existing = out / f"{intake.id}-requirements.md"
            if not existing.exists() or existing.read_text(encoding='utf-8', errors='replace') == \
                    ticket_intake.requirements_file(intake):
                break
    existing = out / f"{intake.id}-requirements.md"
    if existing.exists() and not args.force and \
            existing.read_text(encoding='utf-8', errors='replace') != ticket_intake.requirements_file(intake):
        print(f"❌ {existing} already exists and says something else: it was edited by hand, or it belongs to\n"
              f"   another ticket numbered {intake.id}. Nothing was written. Give this ticket its own id with --id,\n"
              "   write into another folder with -o, or pass --force to replace the files.\n"
              "   To draft journeys from an edited requirements file, use `draft-journeys -r`.")
        sys.exit(2)
    files = {"requirements": str(out / f"{intake.id}-requirements.md"), "summary": str(out / f"{intake.id}-intake.md")}
    journeys_path = out / f"{intake.id}-journeys.yaml"
    drafts, why_no_drafts = None, ""
    if not args.url:
        why_no_drafts = "None drafted: no `--url` was given, so the application's pages were not looked at."
    elif backend is None:
        why_no_drafts = "None drafted: drafting a journey needs a model, and none is configured (or --no-model was given)."
    elif journeys_path.exists() and not args.force:
        why_no_drafts = (f"None drafted: `{journeys_path}` already exists and may hold journeys someone confirmed. "
                         "It was left as it is. Pass --force to replace it.")
    else:
        print(f"Opening {args.url} in a browser to list its pages, fields and buttons. Nothing is typed or clicked.",
              flush=True)
        try:
            left = {}
            pages = journey_drafts.survey(args.url, extra_paths=(args.page or []) + ticket_intake.pages_named(intake),
                                          max_pages=args.max_pages, headers=headers, report=left)
        except browser_audit.BrowserUnavailable as exc:
            print(f"❌ {exc}")
            sys.exit(2)
        print(f"  {len(pages)} page(s) opened, {len([p for p in pages if p.buttons])} with something to press.")
        if left.get("not_opened"):
            print(f"  {left['not_opened']} more page(s) were not opened: the limit is {args.max_pages}. "
                  "Raise it with --max-pages, or name a page with --page.")
        if left.get("links_skipped"):
            print(f"  {left['links_skipped']} link(s) that look like signing out or deleting, or carry a token, were not followed.")
        if not pages:
            print(f"❌ {args.url} could not be opened: it did not answer, or did not answer with a page.")
            sys.exit(2)
        model = app_audit.build_model(args.app) if args.app else None
        try:
            drafts = ticket_intake.draft(intake, pages, model, backend,
                                         progress=lambda i, n, req_id: print(f"  {i}/{n} {req_id}", flush=True))
        except model_backend.ModelError as exc:
            print(f"❌ {exc}")
            sys.exit(2)
        if not any(d.drafted for d in drafts):
            why_no_drafts = "None could be drafted: " + "; ".join(f"{d.id}: {d.why_not}" for d in drafts)
            drafts = None

    if drafts is not None or journeys_path.exists():
        files["journeys"] = str(journeys_path)
    report = ticket_intake.summary(intake, drafts, files, why_no_drafts)
    try:
        out.mkdir(parents=True, exist_ok=True)
        Path(files["requirements"]).write_text(ticket_intake.requirements_file(intake), encoding='utf-8')
        if drafts is not None:
            journeys_path.write_text(ticket_intake.journeys_file(intake, drafts, backend.describe(), args.url),
                                     encoding='utf-8')
        Path(files["summary"]).write_text(report, encoding='utf-8')
    except OSError as exc:
        print(f"❌ Cannot write into {out}: {exc}")
        sys.exit(2)
    print()
    print(report)
    print(f"Written: {', '.join(sorted(v for k, v in files.items() if k != 'journeys' or drafts is not None))}")


def cmd_ticket_verify(args):
    """Run a ticket's confirmed journeys and say whether the bug is there, or the feature is met."""
    import browser_audit
    import journeys
    import ticket_intake

    try:
        text = Path(args.file).read_bytes().decode('utf-8', errors='replace')
    except OSError as exc:
        print(f"❌ Cannot read journeys file: {exc}")
        sys.exit(2)
    if not args.url.startswith(("http://", "https://")):
        print(f"❌ --url must start with http:// or https://, got: {args.url[:60]}")
        sys.exit(2)
    if args.output and (Path(args.output).is_dir() or not Path(args.output).resolve().parent.is_dir()):
        print(f"❌ --output is the file to write the report to, and {args.output} cannot be written.")
        sys.exit(2)
    loaded, problems = journeys.load(text)
    headers = _headers_from(args)
    results = []
    if loaded:
        try:
            results = journeys.run(loaded, args.url, headers)
        except browser_audit.BrowserUnavailable as exc:
            print(f"❌ {exc}")
            sys.exit(2)
    markdown, code = ticket_intake.verdict(ticket_intake.ticket_of(text), results, problems, args.url)
    if args.output:
        print(markdown.split("\n\n")[2])
        try:
            Path(args.output).write_text(markdown, encoding='utf-8')
            print(f"Report → {args.output}")
        except OSError as exc:
            print(f"❌ The report could not be written: {exc}")
            print(markdown)
    else:
        print(markdown)
    sys.exit(code)


def cmd_permissions(args):
    """The table of who may do what: start one from the code, or write a test for every cell."""
    import app_audit
    import permissions

    if args.init:
        if not args.path or not Path(args.path).is_dir():
            print("❌ --init needs the application folder: permissions <folder> --init")
            sys.exit(2)
        roles = [r.strip() for r in args.roles.split(",") if r.strip()]
        text = permissions.draft(app_audit.build_model(args.path), roles)
        Path(args.output or 'permissions.yaml').write_text(text, encoding='utf-8')
        print(f"Draft permissions table → {args.output or 'permissions.yaml'}")
        print("It describes what the code appears to do today. Correct it to what the product should do.")
        return
    if not args.tests:
        print("❌ Say what to do: --init to start a table from the code, or --tests FILE to write tests from one.")
        sys.exit(2)
    try:
        policy = permissions.load(Path(args.tests).read_text(encoding='utf-8'))
    except OSError as exc:
        print(f"❌ Cannot read permissions file: {exc}")
        sys.exit(2)
    if policy.problems or not policy.rules:
        for problem in policy.problems or ["the file has no rules"]:
            print(f"❌ {problem}")
        sys.exit(2)
    output = args.output or 'test_permissions_generated.py'
    Path(output).write_text(permissions.tests(policy), encoding='utf-8')
    cells = len(policy.rules) * len(policy.roles)
    refused = sum(len(policy.roles) - len(rule.allow) for rule in policy.rules)
    print(f"{cells} permission tests ({refused} of them refusals) → {output}")
    print("Run them against a TEST environment only: they send real requests.")
    print("  PERMISSIONS_BASE_URL=http://localhost:8000 ROLE_<NAME>_TOKEN=... pytest " + output)
    print("Tests that would change data are skipped unless PERMISSIONS_ALLOW_WRITES=1.")


def cmd_trace(args):
    """Requirement traceability: which requirement does each test check?"""
    import traceability

    try:
        text = Path(args.requirements).read_text(encoding='utf-8')
    except OSError as exc:
        print(f"❌ Cannot read requirements file: {exc}")
        sys.exit(2)
    requirements = traceability.extract_requirements(text)
    if not requirements:
        print("❌ No requirement ids found. A requirement line starts with an id such as REQ-12 or US-7.")
        sys.exit(2)
    report = traceability.build_report(requirements, traceability.scan_tests(args.tests))
    markdown = traceability.render_markdown(report)
    if args.output:
        Path(args.output).write_text(markdown, encoding='utf-8')
        print(f"Report → {args.output}")
    else:
        print(markdown)
    sys.exit(0 if report.ok else 1)


def cmd_validate(args):
    """Test validation: does each test fail when the response is wrong?"""
    import validation

    result = validation.validate_tests(args.tests, timeout=args.timeout)
    markdown = validation.render_markdown(result)
    if args.output:
        Path(args.output).write_text(markdown, encoding='utf-8')
        print(f"Report → {args.output}")
    else:
        print(markdown)
    sys.exit(2 if result.problem else (0 if result.ok else 1))


def cmd_analyze_code(args):
    """
    Analyze API source code and generate pytest tests directly.

    Pipeline:
        source file → CodeAnalyzer → endpoints → RequestBodyHandler → test files
    """
    from pathlib import Path
    from code_analyzer import CodeAnalyzer
    from request_body_handler import RequestBodyHandler

    source_path = Path(args.api)
    if not source_path.exists():
        print(f"❌ Error: File '{args.api}' not found")
        sys.exit(1)

    source = source_path.read_text(encoding='utf-8')
    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n🔍 Analyzing: {source_path.name}")

    analyzer = CodeAnalyzer()
    endpoints = analyzer.analyze(source, framework=getattr(args, 'framework', None))

    if not endpoints:
        print("⚠️  No endpoints found. Check that the file contains API route definitions.")
        sys.exit(1)

    print(analyzer.generate_summary(endpoints))
    print(f"\n💻 Generating pytest files in: {output_dir}/")

    body_handler = RequestBodyHandler()
    generated = []

    for ep in endpoints:
        # generate_complete_test_file: class-organised, min test counts, edge cases included
        test_code = body_handler.generate_complete_test_file(
            ep,
            auth_required=ep.get('auth_required', False),
            include_edge_cases=ep.get('method', 'GET') in ('POST', 'PUT', 'PATCH', 'DELETE'),
        )

        safe_name = re.sub(r'[^a-zA-Z0-9_]', '_', ep.get('name', 'endpoint'))
        filename = f"test_{safe_name}.py"
        filepath = output_dir / filename
        filepath.write_text(test_code, encoding='utf-8')
        generated.append(filename)
        test_count = body_handler.count_tests(test_code)
        print(f"  ✓ {ep['method']:6s} {ep['path']:30s} → {filename} ({test_count} tests)")

    print(f"\n✅ Generated {len(generated)} test file(s)")

    # Optional: inject real test data and generate conftest.py
    if getattr(args, 'test_data', None):
        from data_manager import DataManager
        dm = DataManager()
        try:
            dm.load(args.test_data)
        except Exception as exc:
            print(f"⚠️  Could not load test data: {exc}")
        else:
            print(f"\n💉 Injecting data from: {args.test_data}")
            for fname in generated:
                fpath = output_dir / fname
                original = fpath.read_text(encoding='utf-8')
                injected = dm.inject_into_tests(original)
                fpath.write_text(injected, encoding='utf-8')
                if injected != original:
                    print(f"   ✓ Injected → {fname}")

            conftest_path = output_dir / 'conftest.py'
            dm.generate_conftest(str(conftest_path))

    print(f"\n   Run them with:  pytest {output_dir}/ -v")


def main():
    """Main CLI entry point."""
    parser = argparse.ArgumentParser(
        description='AI Testing Agent - Autonomous pytest generation powered by Claude',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Analyze requirements
  python cli.py analyze requirements.txt

  # Generate pytest code
  python cli.py generate requirements.txt

  # Run full autonomous workflow
  python cli.py run requirements.txt --api-key YOUR_KEY

  # Parse an OpenAPI spec
  python cli.py run openapi.yaml

  # Run with compliance tagging
  python cli.py run openapi.yaml --compliance compliance.yaml

  # Generate HTML report
  python cli.py report requirements.txt --format html
        """
    )
    
    parser.add_argument(
        '--version',
        action='version',
        version=f'AI Testing Agent v{__version__}'
    )
    
    parser.add_argument(
        '--api-key',
        help='Anthropic API key (or set ANTHROPIC_API_KEY env var)',
        default=None
    )

    parser.add_argument(
        '--no-telemetry',
        action='store_true',
        help='Disable anonymous usage analytics for this session',
        default=False
    )
    
    subparsers = parser.add_subparsers(dest='command', help='Command to run')
    
    # Analytics status command
    analytics_status_parser = subparsers.add_parser(
        'analytics',
        help='Show analytics status and privacy information'
    )
    
    # Analytics disable command
    analytics_disable_parser = subparsers.add_parser(
        'analytics-disable',
        help='Permanently disable analytics/telemetry'
    )
    
    # Usage command
    subparsers.add_parser(
        'usage',
        help='Display session usage statistics'
    )

    # Analyze command
    analyze_parser = subparsers.add_parser(
        'analyze',
        help='Analyze requirements and generate test cases'
    )
    analyze_parser.add_argument(
        'requirements',
        help='Path to requirements file (supports .txt, .md, .pdf, .docx)'
    )
    
    # Generate command
    generate_parser = subparsers.add_parser(
        'generate',
        help='Generate pytest code from requirements'
    )
    generate_parser.add_argument(
        'requirements',
        help='Path to requirements file (supports .txt, .md, .pdf, .docx)'
    )
    
    # Run command
    run_parser = subparsers.add_parser(
        'run',
        help='Run full autonomous testing workflow'
    )
    run_parser.add_argument(
        'requirements',
        help=(
            'Path to requirements file (.txt, .md, .pdf, .docx) '
            'or an OpenAPI/Swagger spec (.yaml, .yml, .json)'
        )
    )
    run_parser.add_argument(
        '--output',
        help='Directory to save generated tests (default: ./test_output)',
        default='./test_output'
    )
    run_parser.add_argument(
        '--spec',
        action='store_true',
        help='Force OpenAPI spec ingestion mode (auto-detected by default)'
    )
    run_parser.add_argument(
        '--analyze',
        action='store_true',
        help='After generating tests, run them and AI-analyze any failures'
    )
    run_parser.add_argument(
        '--compliance',
        metavar='COMPLIANCE_YAML',
        help='Path to compliance.yaml — injects HIPAA/NIST/ISO marks into generated tests'
    )

    # Compliance report command
    compliance_report_parser = subparsers.add_parser(
        'compliance-report',
        help='Generate a compliance coverage report from existing test output'
    )
    compliance_report_parser.add_argument(
        'test_dir',
        help='Directory containing generated test files (e.g. test_output/)'
    )
    compliance_report_parser.add_argument(
        '--compliance',
        metavar='COMPLIANCE_YAML',
        required=True,
        help='Path to compliance.yaml defining frameworks and custom mappings'
    )
    compliance_report_parser.add_argument(
        '--format',
        choices=['text', 'markdown', 'json'],
        default='text',
        help='Output format (default: text)'
    )
    compliance_report_parser.add_argument(
        '--out',
        metavar='FILE',
        help='Write report to FILE instead of stdout'
    )

    # Failures command (standalone analysis of existing test files)
    failures_parser = subparsers.add_parser(
        'failures',
        help='Run pytest on existing test files and AI-analyze any failures'
    )
    failures_parser.add_argument(
        'paths',
        nargs='+',
        help='Test files or directories to run (e.g. test_output/test_pets.py)'
    )
    failures_parser.add_argument(
        '--json',
        action='store_true',
        dest='json_output',
        help='Output analysis as JSON instead of human-readable text'
    )

    # Report command
    report_parser = subparsers.add_parser(
        'report',
        help='Generate test report'
    )
    report_parser.add_argument(
        'requirements',
        help='Path to requirements file'
    )
    report_parser.add_argument(
        '--format',
        choices=['html', 'json', 'markdown'],
        default='html',
        help='Report format (default: html)'
    )

    # Env command (Task G: environment management)
    env_parser = subparsers.add_parser(
        'env',
        help='Manage environments (dev / staging / prod)',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            'Create and switch between named environments.\n\n'
            'Examples:\n'
            '  python cli.py env init                            # create dev/staging/prod defaults\n'
            '  python cli.py env list                            # list all environments\n'
            '  python cli.py env create staging https://staging.api.com\n'
            '  python cli.py env use staging                     # switch active environment\n'
            '  python cli.py env show                            # show active environment\n'
            '  python cli.py env set API_KEY abc123              # set a variable\n'
            '  python cli.py env export dev dev_env.yaml\n'
            '  python cli.py env import dev_env.yaml'
        ),
    )
    env_sub = env_parser.add_subparsers(dest='env_action', help='Action')

    env_sub.add_parser('list', help='List all environments')
    env_sub.add_parser('init', help='Create default dev/staging/prod environments')
    env_sub.add_parser('show', help='Show the active environment')

    _e_create = env_sub.add_parser('create', help='Create a new environment')
    _e_create.add_argument('name', help='Environment name (e.g. staging)')
    _e_create.add_argument('url', help='Base URL (e.g. https://staging.api.com)')
    _e_create.add_argument('--vars', help='Additional variables as JSON string', default=None)

    _e_use = env_sub.add_parser('use', help='Switch active environment')
    _e_use.add_argument('name', help='Environment name')

    _e_set = env_sub.add_parser('set', help='Set a variable in the active environment')
    _e_set.add_argument('key', help='Variable name')
    _e_set.add_argument('value', help='Variable value')
    _e_set.add_argument('--env', dest='name', help='Target environment (default: active)', default=None)

    _e_del = env_sub.add_parser('delete', help='Delete an environment')
    _e_del.add_argument('name', help='Environment name')
    _e_del.add_argument('--force', action='store_true', help='Skip confirmation prompt')

    _e_exp = env_sub.add_parser('export', help='Export environment to YAML/JSON')
    _e_exp.add_argument('name', help='Environment name')
    _e_exp.add_argument('output', help='Output file path (.yaml or .json)')

    _e_imp = env_sub.add_parser('import', help='Import environment from file')
    _e_imp.add_argument('file', help='Input file path')
    _e_imp.add_argument('--name', help='Override environment name', default=None)

    env_parser.set_defaults(func=cmd_env)

    # Test-data command (Task D: manage test data files)
    td_parser = subparsers.add_parser(
        'test-data',
        help='Manage test data (YAML/Excel/JSON) for generated tests',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            'Create, validate, and apply test data files.\n\n'
            'Examples:\n'
            '  python cli.py test-data example                   # create example YAML\n'
            '  python cli.py test-data validate test_data.yaml   # validate a file\n'
            '  python cli.py test-data init                      # interactive wizard'
        ),
    )
    td_sub = td_parser.add_subparsers(dest='td_action', help='Action')

    # test-data example
    td_example = td_sub.add_parser('example', help='Generate an example test_data.yaml')
    td_example.add_argument('--output', default='test_data_example.yaml',
                            help='Output filename (default: test_data_example.yaml)')

    # test-data validate
    td_validate = td_sub.add_parser('validate', help='Validate a test data file')
    td_validate.add_argument('file', help='Path to test data file (YAML/JSON)')

    # test-data init
    td_sub.add_parser('init', help='Run the interactive wizard to create test_data.yaml')

    td_parser.set_defaults(func=cmd_test_data)

    # Chains command — multi-endpoint chain test generation
    chains_parser = subparsers.add_parser(
        'chains',
        help='Detect and generate multi-endpoint integration chain tests from an OpenAPI spec',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            'Analyze endpoint dependencies and generate integration tests that\n'
            'chain multiple API calls, threading captured values between steps.\n\n'
            'Examples:\n'
            '  python cli.py chains openapi.yaml\n'
            '  python cli.py chains openapi.yaml --output ./test_output\n'
            '  python cli.py chains openapi.yaml --list\n'
        ),
    )
    chains_parser.add_argument(
        'spec',
        help='Path to OpenAPI/Swagger spec (.yaml, .yml, .json)'
    )
    chains_parser.add_argument(
        '--output',
        help='Directory to write test_chains.py (default: ./test_output)',
        default='./test_output'
    )
    chains_parser.add_argument(
        '--list',
        action='store_true',
        help='Print detected chains without generating test files'
    )

    # Analyze-code command (Task E: generate tests directly from API source)
    analyze_code_parser = subparsers.add_parser(
        'analyze-code',
        help='Generate tests directly from API source code (FastAPI, Flask, Express, OpenAPI)',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            'Analyze API source code and generate runnable pytest files.\n\n'
            'Examples:\n'
            '  python cli.py analyze-code myapi.py\n'
            '  python cli.py analyze-code myapi.py --output ./tests\n'
            '  python cli.py analyze-code openapi.yaml --framework openapi\n'
            '  python cli.py analyze-code routes.js --framework express'
        ),
    )
    analyze_code_parser.add_argument(
        'api',
        help='Path to API source file (.py, .js, .yaml, .yml, .json, .txt)'
    )
    analyze_code_parser.add_argument(
        '--output',
        help='Directory to save generated tests (default: ./test_output)',
        default='./test_output'
    )
    analyze_code_parser.add_argument(
        '--framework',
        choices=['fastapi', 'flask', 'express', 'openapi', 'plain_text'],
        help='Force a specific framework (default: auto-detect)',
        default=None
    )
    analyze_code_parser.add_argument(
        '--test-data',
        help='Path to test_data.yaml (injects real credentials/BASE_URL + generates conftest.py)',
        default=None,
        dest='test_data'
    )

    # Application audit (roadmap stage 4, first version)
    audit_parser = subparsers.add_parser(
        'audit',
        help='Check that the frontend, backend, API spec and database of an application agree'
    )
    audit_parser.add_argument('path', help='Root directory of the application source')
    audit_parser.add_argument('--output', '-o', help='Write the Markdown report to this file')
    audit_parser.add_argument('--tests-out', metavar='FILE',
                              help='Write a pytest file with one test per finding a request can settle')
    audit_parser.add_argument('--save', metavar='FILE',
                              help='Save the findings as JSON, to compare a later audit with')
    audit_parser.add_argument('--baseline', metavar='FILE',
                              help='Report only what changed since a saved audit; exit 1 only for a new fault')
    audit_parser.add_argument('--permissions', '-p',
                              help='Permissions table (roles against routes); also check the code against it')
    audit_parser.add_argument('--links',
                              help='Links file from the `link` command; only confirmed links are used')
    audit_parser.add_argument('--requirements', '-r',
                              help='Requirements file; also check the code against requirements that name a route')

    # One report from every check
    report_parser = subparsers.add_parser(
        'full-report',
        help='One report from every check: source, requirements, permissions, tests and browser'
    )
    report_parser.add_argument('path', help='Root directory of the application source')
    report_parser.add_argument('--requirements', '-r', help='Requirements file')
    report_parser.add_argument('--links', help='Confirmed links between requirements and routes')
    report_parser.add_argument('--permissions', '-p', help='Permissions table')
    report_parser.add_argument('--tests', nargs='+', help='Test files or folders, to line up with the requirements')
    report_parser.add_argument('--validate', action='store_true',
                               help='Also run the tests twice to show whether each can fail (needs the system they call)')
    report_parser.add_argument('--timeout', type=int, default=300, help='Seconds allowed for each test run (default 300)')
    report_parser.add_argument('--url', help='Where a TEST environment runs, to check it in a browser')
    report_parser.add_argument('--max-pages', type=int, default=25, help='Pages the browser opens at most (default 25)')
    report_parser.add_argument('--click', action='store_true', help='Let the browser click buttons that do not look destructive')
    report_parser.add_argument('--header', action='append', metavar="'Name: value'", help='A header for the browser, e.g. to sign in')
    report_parser.add_argument('--output', '-o', help='Write the Markdown report to this file')
    report_parser.add_argument('--html', help='Also write a self-contained HTML report to this file')

    # Browser check (roadmap stage 7)
    browse_parser = subparsers.add_parser(
        'browse',
        help='Open the running application in a browser, follow its links and report what fails'
    )
    browse_parser.add_argument('url', help='Where the application runs, e.g. http://localhost:3000 (a TEST environment)')
    browse_parser.add_argument('--source', help='Application source folder, to compare with the backend routes')
    browse_parser.add_argument('--max-pages', type=int, default=25, help='How many pages to open at most (default 25)')
    browse_parser.add_argument('--click', action='store_true',
                               help='Also click buttons outside forms whose label does not look destructive')
    browse_parser.add_argument('--header', action='append', metavar="'Name: value'",
                               help='A header sent with every request, e.g. to sign in; may be repeated')
    browse_parser.add_argument('--output', '-o', help='Write the Markdown report to this file')

    # The agent: every stage in order, testing the audit's own suspicions
    agent_parser = subparsers.add_parser(
        'agent',
        help='Audit an application end to end: read it, test the findings on a running system, report what was not done'
    )
    agent_parser.add_argument('path', help='Root directory of the application source')
    agent_parser.add_argument('--requirements', '-r', help='Requirements file (ids such as REQ-12)')
    agent_parser.add_argument('--links', help='Confirmed links between requirements and routes (from `link`)')
    agent_parser.add_argument('--permissions', '-p', help='Permissions table (YAML)')
    agent_parser.add_argument('--url', help='Where a TEST environment runs. Without it nothing is sent anywhere')
    agent_parser.add_argument('--authorization', help='Required for any machine but this one: who gave written '
                              'permission and where it is filed. Recorded in the report')
    agent_parser.add_argument('--allow-writes', action='store_true',
                              help='Let tests send POST, PUT, PATCH and DELETE. A real fault then takes effect')
    agent_parser.add_argument('--no-browser', action='store_true', help='Do not open the application in a browser')
    agent_parser.add_argument('--no-model', action='store_true', help='Do not use a model even if one is configured')
    agent_parser.add_argument('--memory', help='A file that remembers earlier runs, so the report says what was '
                              'fixed, what is new, what came back and which checks stopped running')
    agent_parser.add_argument('--sign-in', help='A file saying how each role signs in, so the agent signs in itself. '
                              'Passwords are named as environment variables, never written in it')
    agent_parser.add_argument('--spec', help='API spec (OpenAPI or Swagger), a file or an address, for request bodies. '
                              'Without it the source and the test address are searched')
    agent_parser.add_argument('--journeys', help='Journeys file (YAML) to carry out in the page')
    agent_parser.add_argument('--header', action='append', metavar="'Name: value'",
                              help='A header sent by the browser, e.g. to sign in; may be repeated')
    agent_parser.add_argument('--tests', nargs='+', help='Existing tests, to line up with the requirements')
    agent_parser.add_argument('--validate', action='store_true', help='Also check that each existing test can fail')
    agent_parser.add_argument('--api-key', help='Anthropic API key (or ANTHROPIC_API_KEY); a local model needs none')
    agent_parser.add_argument('--out-dir', help='Write report.md, report.html, run.json, the generated tests and '
                              'the proposed links here')

    # Automation: a suite to keep
    automate_parser = subparsers.add_parser(
        'automate',
        help='Write an automated test suite for the backend (from the API spec) and the frontend (pages, journeys)'
    )
    automate_parser.add_argument('path', help='Root directory of the application source')
    automate_parser.add_argument('--output', '-o', default='automation', help='Folder to write (default: automation)')
    automate_parser.add_argument('--url', help='Where a TEST environment runs: used to find the spec and the pages')
    automate_parser.add_argument('--authorization', help='Required for any machine but this one: who gave written '
                                 'permission and where it is filed')
    automate_parser.add_argument('--spec', help='API spec (OpenAPI or Swagger), a file or an address')
    automate_parser.add_argument('--sign-in', help='A file saying how each role signs in; copied into the suite')
    automate_parser.add_argument('--journeys', help='Journeys file (YAML); each becomes a test')
    automate_parser.add_argument('--no-browser', action='store_true', help='Do not open the application in a browser')
    automate_parser.add_argument('--max-pages', type=int, default=25, help='How many pages to open at most (default 25)')
    automate_parser.add_argument('--force', action='store_true', help='Write into a folder that is not empty')

    # Journeys: a requirement carried out in the page, then checked in the backend
    journey_parser = subparsers.add_parser(
        'journey',
        help='Carry out requirements in the page, step by step, and check the backend agrees'
    )
    journey_parser.add_argument('file', help='Journeys file (YAML)')
    journey_parser.add_argument('--url', required=True, help='Where the application runs (a TEST environment)')
    journey_parser.add_argument('--header', action='append', metavar="'Name: value'",
                                help='A header sent with every request, e.g. to sign in; may be repeated')
    journey_parser.add_argument('--output', '-o', help='Write the Markdown report to this file')

    # Model-drafted journeys, for a person to confirm
    draft_parser = subparsers.add_parser(
        'draft-journeys',
        help='Ask a model (local or API) to draft a journey for each requirement, for a person to confirm'
    )
    draft_parser.add_argument('path', help='Root directory of the application source (for its routes)')
    draft_parser.add_argument('--requirements', '-r', required=True, help='Requirements file')
    draft_parser.add_argument('--url', required=True, help='Where the application runs (a TEST environment)')
    draft_parser.add_argument('--page', action='append', metavar='/path',
                              help='A page to look at that no link leads to; may be repeated')
    draft_parser.add_argument('--max-pages', type=int, default=25, help='How many pages to open at most (default: 25)')
    draft_parser.add_argument('--header', action='append', metavar="'Name: value'",
                              help='A header sent with every request, e.g. to sign in; may be repeated')
    draft_parser.add_argument('--output', '-o', default='journey-drafts.yaml',
                              help='Where to write the drafts (default: journey-drafts.yaml)')
    draft_parser.add_argument('--force', action='store_true', help='Replace the drafts file if it already exists')

    # A pasted bug report or feature request → requirements and draft journeys
    ticket_parser = subparsers.add_parser(
        'ticket',
        help='Turn a pasted bug report or feature request into requirements and draft journeys, for a person to confirm'
    )
    ticket_parser.add_argument('ticket', help="A text file holding the ticket, or - to read it from standard input")
    ticket_parser.add_argument('--id', help='The ticket id, e.g. BUG-142 (default: the first id in the ticket, else TKT-1)')
    ticket_parser.add_argument('--kind', choices=['bug', 'feature'], help='Say what it is instead of working it out')
    ticket_parser.add_argument('--app', help='Root directory of the application source (for its routes)')
    ticket_parser.add_argument('--url', help='Where the application runs (a TEST environment); needed to draft journeys')
    ticket_parser.add_argument('--page', action='append', metavar='/path',
                               help='A page to look at that no link leads to; may be repeated')
    ticket_parser.add_argument('--max-pages', type=int, default=25, help='How many pages to open at most (default: 25)')
    ticket_parser.add_argument('--header', action='append', metavar="'Name: value'",
                               help='A header sent with every request, e.g. to sign in; may be repeated')
    ticket_parser.add_argument('--no-model', action='store_true',
                               help="Send nothing to a model: use the ticket's own headings only (no journeys are drafted)")
    ticket_parser.add_argument('--force', action='store_true', help='Replace an existing journeys file for this ticket')
    ticket_parser.add_argument('--output', '-o', default='.', help='Folder to write the files into (default: here)')

    verify_parser = subparsers.add_parser(
        'ticket-verify',
        help="Run a ticket's confirmed journeys: is the bug there, is the feature met"
    )
    verify_parser.add_argument('file', help='The journeys file written by `ticket`')
    verify_parser.add_argument('--url', required=True, help='Where the application runs (a TEST environment)')
    verify_parser.add_argument('--header', action='append', metavar="'Name: value'",
                               help='A header sent with every request, e.g. to sign in; may be repeated')
    verify_parser.add_argument('--output', '-o', help='Write the Markdown report to this file')

    # Model-proposed links between requirements and code
    link_parser = subparsers.add_parser(
        'link',
        help='Ask a model (local or API) to propose which routes each requirement is about'
    )
    link_parser.add_argument('path', help='Root directory of the application source')
    link_parser.add_argument('--requirements', '-r', required=True, help='Requirements file')
    link_parser.add_argument('--output', '-o', default='requirement-links.yaml',
                             help='Where to write the proposed links (default: requirement-links.yaml)')

    # Roles against actions (roadmap stage 6)
    perm_parser = subparsers.add_parser(
        'permissions',
        help='Who may do what: start a permissions table from the code, or write a test for every cell'
    )
    perm_parser.add_argument('path', nargs='?', help='Root directory of the application source (for --init)')
    perm_parser.add_argument('--init', action='store_true', help='Write a draft table from what the code does today')
    perm_parser.add_argument('--roles', default='user,admin', help='Signed-in roles for --init (default: user,admin)')
    perm_parser.add_argument('--tests', metavar='PERMISSIONS_FILE', help='Write one pytest test per role and route')
    perm_parser.add_argument('--output', '-o', help='Output file')

    # Traceability (roadmap stage 2)
    trace_parser = subparsers.add_parser(
        'trace',
        help='Show which requirement each test checks, and which requirements have no test'
    )
    trace_parser.add_argument('requirements', help='Requirements document with ids such as REQ-12')
    trace_parser.add_argument('tests', nargs='+', help='Test files or directories')
    trace_parser.add_argument('--output', '-o', help='Write the Markdown report to this file')

    # Validation (roadmap stage 3)
    validate_parser = subparsers.add_parser(
        'validate',
        help='Check that each passing test fails when the HTTP response is wrong'
    )
    validate_parser.add_argument('tests', nargs='+', help='Test files or directories')
    validate_parser.add_argument('--output', '-o', help='Write the Markdown report to this file')
    validate_parser.add_argument('--timeout', type=int, default=300, help='Seconds per pytest run')

    # Request command (Postman replacement)
    add_request_command(subparsers)

    # Collection command
    add_collection_command(subparsers)

    args = parser.parse_args()
    
    if not args.command:
        parser.print_help()
        sys.exit(1)
    
    # Route to appropriate command
    if args.command == 'analytics':
        cmd_analytics_status(args)
    elif args.command == 'analytics-disable':
        cmd_analytics_disable(args)
    elif args.command == 'usage':
        cmd_usage(args)
    elif args.command == 'analyze':
        cmd_analyze(args)
    elif args.command == 'generate':
        cmd_generate(args)
    elif args.command == 'run':
        cmd_run(args)
    elif args.command == 'failures':
        cmd_failures(args)
    elif args.command == 'compliance-report':
        cmd_compliance_report(args)
    elif args.command == 'report':
        cmd_report(args)
    elif args.command == 'request':
        handle_request_command(args)
    elif args.command == 'collection':
        handle_collection_command(args)
    elif args.command == 'chains':
        cmd_chains(args)
    elif args.command == 'analyze-code':
        cmd_analyze_code(args)
    elif args.command == 'audit':
        cmd_audit(args)
    elif args.command == 'automate':
        cmd_automate(args)
    elif args.command == 'agent':
        cmd_agent(args)
    elif args.command == 'link':
        cmd_link(args)
    elif args.command == 'journey':
        cmd_journey(args)
    elif args.command == 'draft-journeys':
        cmd_draft_journeys(args)
    elif args.command == 'ticket':
        cmd_ticket(args)
    elif args.command == 'ticket-verify':
        cmd_ticket_verify(args)
    elif args.command == 'browse':
        cmd_browse(args)
    elif args.command == 'full-report':
        cmd_full_report(args)
    elif args.command == 'permissions':
        cmd_permissions(args)
    elif args.command == 'trace':
        cmd_trace(args)
    elif args.command == 'validate':
        cmd_validate(args)
    elif args.command == 'test-data':
        cmd_test_data(args)
    elif args.command == 'env':
        cmd_env(args)


if __name__ == '__main__':
    main()
