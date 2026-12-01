# Demo script (5 minutes, live)

Run `uv run --locked pharos-api` and open http://127.0.0.1:8000. Every number below is what the tool returns for the bundled synthetic packages; none is typed in.

The recorded [2:01 judge cut](media/pharos-judge-demo.mp4) is the buying-decision and delivered-scope story. This longer script adds the evidence pages, bid leveling and the Vendor desk.

**0:00 – Problem (25 s).** "A vendor offers an alternate transformer 52 weeks faster. The buyer needs the project to recover four weeks. A document checker says the impedance is 0.75 % low. It does not say what that changes, or whether the energization date moves." On screen: *The vendor says 52 weeks faster. Pharos tells the buyer how many of those weeks the project can actually use, and what has to be true to get them.*

**0:25 – The two-week answer (55 s).** Select **Buyer demo: two weeks for $15,000**. Read the headline: the alternate meets the two-week target, the documented extra is **$15,000**, and switchgear must be ready by **week 78**. Point at the four stat tiles (**82** baseline, **52** weeks earlier, **2** recoverable, **Switchgear** controls the milestone). Below the answer: the options table at one milestone, then PO lines ranked by effect on the date. No cost appears unless a quote supports it.

**1:20 – Change only the target (45 s).** Set **Weeks to recover** to **4** and press **Recalculate**. The answer becomes **No, not from this swap alone**. The combined path is **$57,000** and can model six weeks, but the example contract makes only two late weeks avoidable: **$50,000** of exposure leaves the plan **$7,000 short**. The next call is the switchgear vendor, not a purchase recommendation. History keeps the two-week and four-week briefs side by side.

**2:05 – Evidence, not adjectives (50 s).** Open the **Findings** tab. Each finding is a label, never "approved". Open the documented finding: requirement on the left, supplier support on the right, each with document, revision and page. Click **open page 1**: the source page opens with the quoted line highlighted. Open **Clarification queue**: the vendor and engineer questions are already drafted; ticking one records that it was sent. Impedance and heat stay with the engineer — Pharos issues no electrical clearance.

**2:55 – Delivered scope changes the ranking (35 s).** Select **Buyer demo: compare three expedite offers on delivered scope**. The **$8,000** rush premium becomes **$46,000** once the separately quoted freight is added. At four weeks the **$27,000** delivered offer meets the target. At six weeks the **$61,000** combined plan earns its place. The tentative offer stays visible with its missing scope.

**3:30 – Level five bids (40 s).** Open **Bid leveling** and run the five-bid sample. Aster excludes freight and gets a **$7,500** planning plug from two comparable peers. Dover's lines total **$111,000** against its **$104,000** stated subtotal. Both stay out of the comparable price list. The subtotal audit is arithmetic on the submitted lines, not a negotiated price.

**4:10 – Source and pre-qualify vendors (40 s).** Open **Vendor desk**. Run the sourced-registry sample: **1 of 5** entries matches every required criterion. Northline is shortlisted with cited claims; Gulf Coast is excluded for missing **UL listed**, Cascade for location, Uncited for a missing source URL and date, and Lone Star for insufficient **5 MVA** capability. Then run the packet sample: **10 pass, 1 flag** for a 2024 litigation disclosure, packet status **pass_with_flags**, confidence **1.0 = 11 of 11 criteria evidenced**. Missing evidence would be `needs_data`, not a pass.

**4:50 – Agent interface and honesty (20 s).** In a terminal, `uv run --locked python examples/mcp_client_demo.py` returns the same decision over MCP: 14 tools, seven specialist jobs, structured JSON, confidence and named human hand-offs. Close on: synthetic data, no electrical clearance, first-run blind results published including the misses, and **$0** model API fees on the default path.
