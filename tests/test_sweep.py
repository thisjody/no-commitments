from grant_audit.sdl import ZERO, build, dummy, parse
from grant_audit.sweep import plan, sweep
from grant_audit.transport import auth_header

SDL = '''
"""A doc"""
scalar DateTime
enum Health { onTrack atRisk }
input IssueUpdateInput {
  """the title"""
  title: String
  stateId: String
}
input ProjectUpdateCreateInput { projectId: String! health: Health! body: String when: DateTime! tags: [String!]! }
type Issue { id: ID! }
type IssuePayload { success: Boolean! }
type Mutation {
  """Updates an issue."""
  issueUpdate(
    """id"""
    id: String!
    input: IssueUpdateInput!
  ): IssuePayload!
  projectUpdateCreate(input: ProjectUpdateCreateInput!): IssuePayload!
  logout(reason: String): Boolean!
  userSuspend(id: String!): IssuePayload!
  oldThing(id: String!): IssuePayload! @deprecated(reason: "x")
  fileUpload(contentType: String!, filename: String!, size: Int!): IssuePayload!
}
'''


def test_parse_and_build():
    s = parse(SDL)
    assert set(s["mutations"]) == {"issueUpdate", "projectUpdateCreate", "logout", "userSuspend", "oldThing", "fileUpload"}
    assert s["mutations"]["oldThing"]["deprecated"]
    q, v = build(s, "issueUpdate")
    assert q == "mutation($id:String!,$input:IssueUpdateInput!){issueUpdate(id:$id,input:$input){__typename}}"
    assert v == {"id": ZERO, "input": {}}
    q, v = build(s, "projectUpdateCreate")
    assert v["input"] == {"projectId": ZERO, "health": "onTrack", "when": "2099-01-01T00:00:00.000Z", "tags": [ZERO]}
    q, v = build(s, "logout")
    assert q == "mutation{logout}" and v == {}
    assert build(s, "fileUpload")[1]["size"] == 1


def test_unsafe_calls_are_never_tried():
    s = parse(SDL)
    safe, skipped = plan(s)
    assert "logout" in skipped and "userSuspend" in skipped and "issueUpdate" in safe
    seen = []

    def call(key, q, v):
        seen.append(q)
        return 200, {"errors": [{"message": "Invalid scope: `write` required", "extensions": {"type": "forbidden"}}]}

    rep = sweep(s, "k", call=call)
    assert not any("logout" in q or "userSuspend" in q for q in seen)
    assert rep["tried"] == 4 and rep["refused"] == 4 and rep["total_write_calls"] == 6


def test_red_a_call_that_goes_through_is_named():
    s = parse(SDL)

    def call(key, q, v):
        if "fileUpload" in q:
            return 200, {"data": {"fileUpload": {"__typename": "X"}}}
        if "issueUpdate" in q:
            return 200, {"errors": [{"message": "Entity not found", "extensions": {"type": "invalid input"}}]}
        return 200, {"errors": [{"message": "Invalid scope: `write` required", "extensions": {"type": "forbidden"}}]}

    rep = sweep(s, "k", call=call)
    assert rep["went_through"] == ["fileUpload"] and rep["not_refused_on_permission"] == ["issueUpdate"]


def test_auth_header():
    assert auth_header("lin_api_x") == "lin_api_x" and auth_header("lin_oauth_x") == "Bearer lin_oauth_x"


def test_dummy_depth_is_bounded():
    s = parse("input A { b: B! }\ninput B { a: A! }\ntype Mutation {\n  x(a: A!): Boolean!\n}\n")
    assert build(s, "x")  # does not recurse forever
