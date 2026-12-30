"""Install the SRE adapter into a Nightingale v9.4.0 source checkout."""
import argparse
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("--offline", action="store_true", help="omit the periodic GitHub version lookup")
    args = parser.parse_args()
    root = args.upstream
    center = root / "center/center.go"
    marker = "\tcenterRouter.Config(r)"
    hook = "\tcenterRouter.AgentToolSourcesHook = centerrt.SREToolSources\n"
    source = center.read_text()
    if source.count(marker) != 1:
        parser.error("unexpected Nightingale router bootstrap")
    router = root / "center/router/router.go"
    routes = router.read_text()
    anchor = '\t\tpages.GET("/ai-agents", rt.auth(), rt.admin(), rt.aiAgentGets)'
    report = ('\t\tpages.GET("/sre-inspections/:task/report", rt.auth(), rt.user(), func(c *gin.Context) {\n'
              '\t\t\tuser, _ := c.MustGet("user").(*models.User)\n'
              '\t\t\tSREInspectionReport(c.Writer, c.Request, user, c.Param("task"))\n'
              '\t\t})\n')
    if routes.count(anchor) != 1:
        parser.error("unexpected Nightingale v9.4.0 authenticated routes")
    if report not in routes:
        if '"/sre-inspections/:task/report"' in routes:
            parser.error("conflicting inspection route")
        routes = routes.replace(anchor, report + anchor)
    action = ('\t\tpages.POST("/sre-inspections/actions/:action", rt.auth(), rt.user(), func(c *gin.Context) {\n'
              '\t\t\tuser, _ := c.MustGet("user").(*models.User)\n'
              '\t\t\tSREInspectionAction(c.Writer, c.Request, user, c.Param("action"))\n'
              '\t\t})\n')
    # Remove the retired custom composer endpoint from previously patched trees.
    routes = routes.replace(action, "")
    # Retire the previous overlay's private route when updating a checkout.
    routes = routes.replace('\t\tpages.POST("/sre-query/:id/*url", rt.sreQuery)\n', "")
    # Native tokenAuth runs before dsProxy. Keep that credential at Nightingale.
    proxy = router.with_name("router_proxy.go")
    body = proxy.read_text()
    marker_proxy = "\t\tif ds.AuthJson.BasicAuthUser != \"\" {"
    strip = "\t\treq.Header.Del(DefaultTokenKey)\n"
    if body.count(marker_proxy) != 1:
        parser.error("unexpected Nightingale v9.4.0 proxy")
    if strip + marker_proxy not in body:
        proxy.write_text(body.replace(marker_proxy, strip + marker_proxy))
    router.write_text(routes)
    chat = router.with_name("router_ai_assistant.go")
    text = chat.read_text()
    original = "ParentCtx:   parentCtx,"
    tracked = "ParentCtx:   withInspectionProgress(parentCtx, streamChan),"
    if text.count(original) + text.count(tracked) != 1:
        parser.error("unexpected Nightingale 9.4 chat context")
    chat.write_text(text.replace(original, tracked))
    here = Path(__file__).resolve().parent
    test_source = here.parents[1] / "tests" / "nightingale" / "sre_tool_source_test.go"
    for source_file in (here / "sre_tool_source.go", here / "sre_inspection_progress.go", test_source, test_source.with_name("sre_query_test.go")):
        adapter = root / "center/router" / source_file.name
        adapter.write_bytes(source_file.read_bytes())
    for module, name in (("cluster_inspection", "training-interruption"),
                         ("cluster_inspection", "training-inspection"),
                         ("step_trace", "training-slow-step"),
                         ("profiling", "training-profile-review")):
        skill_source = here.parents[2] / module / "skills" / name / "SKILL.md"
        skill = root / "aiagent/skill/embedded/builtin" / name / "SKILL.md"
        skill.parent.mkdir(parents=True, exist_ok=True)
        skill.write_bytes(skill_source.read_bytes())
    if args.offline:
        lookup = "go version.GetGithubVersion()"
        disabled = 'version.GithubVersion.Store("")'
        if source.count(lookup) + source.count(disabled) != 1:
            parser.error("unexpected Nightingale version lookup")
        source = source.replace(lookup, disabled)
    if hook + marker not in source:
        source = source.replace(marker, hook + marker)
    center.write_text(source)


if __name__ == "__main__":
    main()
