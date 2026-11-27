from mcp.server.fastmcp import FastMCP

from pharos.checks import check_elevator_load, estimate_arrival
from pharos.schedule import assess_delivery_risk


server = FastMCP("Pharos")
server.add_tool(check_elevator_load, structured_output=True)
server.add_tool(estimate_arrival, structured_output=True)
server.add_tool(assess_delivery_risk, structured_output=True)


if __name__ == "__main__":
    server.run(transport="stdio")
