"""Green CLI entry point and command registration.

Commands are grouped under green.commands; shared services are in cli_core.
"""

from .cli_core import app, infer_price_dimension, GreenError, sys
from . import cli_core as _core
from .commands import project as _project
from .commands import definition as _definition
from .commands import agents as _agents
from .commands import docs as _docs
from .commands import fielding as _fielding
from .commands import data as _data
from .commands import estimation as _estimation
from .commands import reports as _reports
from .commands import markets as _markets
from .commands import study as _study

app.add_typer(_core.dimension_app, name="dimension")
app.add_typer(_core.level_app, name="level")
app.add_typer(_core.option_app, name="option")
app.add_typer(_core.prohibit_app, name="prohibit")
app.add_typer(_core.constraint_app, name="constraint")
app.add_typer(_core.interaction_app, name="interaction")
app.add_typer(_core.reference_levels_app, name="reference-levels")
app.add_typer(_core.agent_list_app, name="agent-list")
app.add_typer(_core.agent_app, name="agent")
app.add_typer(_core.design_app, name="design")
app.add_typer(_core.field_app, name="field")
app.add_typer(_core.item_app, name="item")
app.add_typer(_core.docs_app, name="docs")
app.add_typer(_core.workflow_app, name="workflow")
app.add_typer(_core.plan_app, name="plan")
app.add_typer(_core.simulate_app, name="simulate")
app.add_typer(_core.data_app, name="data")
app.add_typer(_core.estimate_app, name="estimate")
app.add_typer(_core.report_app, name="report")
app.add_typer(_core.market_app, name="market")
app.add_typer(_core.project_app, name="project")
app.add_typer(_core.defaults_app, name="defaults")
app.add_typer(_core.product_app, name="product")
app.add_typer(_core.price_point_app, name="price-point")
app.add_typer(_core.feature_app, name="feature")
app.add_typer(_core.study_app, name="study")


def main() -> None:
    try:
        app()
    except GreenError as exc:
        from .output import emit_json, make_payload

        emit_json(
            make_payload(
                "",
                "error",
                None,
                errors=[
                    {
                        "code": exc.code,
                        "message": exc.message,
                        "context": exc.context,
                        "hint": exc.hint,
                    }
                ],
            )
        )
        sys.exit(exc.exit_code)


if __name__ == "__main__":
    main()
