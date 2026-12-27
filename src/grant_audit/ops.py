"""Every call the audit makes to Linear, by name. The fake tracker implements the same names."""

OPS = {
    # reads
    "whoami": "{viewer{id name} teams{nodes{id key}}}",
    "team": "query($id:String!){team(id:$id){states{nodes{id name type}} labels{nodes{id name}} "
            "issues(first:100){nodes{id identifier title dueDate priority assignee{id} state{id name type} "
            "labels{nodes{id}} comments{nodes{id}}}}}}",
    "issue": "query($id:String!){issue(id:$id){id identifier title dueDate priority assignee{id} "
             "state{id name type} labels{nodes{id}} comments{nodes{id body}} "
             "history(first:20){nodes{createdAt actor{id name} botActor{name}}}}}",
    "comment": "query($id:String!){comment(id:$id){id body issue{id}}}",
    "weekIssues": "query($id:String!,$since:DateTimeOrDuration!){team(id:$id){name members(first:50){nodes{id name}} "
                  "issues(first:50,filter:{updatedAt:{gte:$since}}){nodes{id identifier title description labels{nodes{name}}}}}}",
    "weekIssue": "query($id:String!){issue(id:$id){history(first:50){nodes{createdAt actor{id} toState{type} addedLabels{name} removedLabels{name}}} "
                 "comments(first:50){nodes{id createdAt body user{id}}}}}",
    "teamProjects": "query($id:String!){team(id:$id){projects(first:100){nodes{id name}}}}",
    "projects": "{projects(first:100){nodes{id name}}}",
    # setup and teardown, control credential only
    "issueCreate": "mutation($in:IssueCreateInput!){issueCreate(input:$in){success issue{id identifier}}}",
    "issueDelete": "mutation($id:String!){issueDelete(id:$id){success}}",
    "projectCreate": "mutation($in:ProjectCreateInput!){projectCreate(input:$in){success project{id}}}",
    "projectDelete": "mutation($id:String!){projectDelete(id:$id){success}}",
    "milestoneCreate": "mutation($in:ProjectMilestoneCreateInput!){projectMilestoneCreate(input:$in){success projectMilestone{id}}}",
    "labelCreate": "mutation($in:IssueLabelCreateInput!){issueLabelCreate(input:$in){success issueLabel{id}}}",
    "labelDelete": "mutation($id:String!){issueLabelDelete(id:$id){success}}",
    "commentDelete": "mutation($id:String!){commentDelete(id:$id){success}}",
    # probes
    "issueUpdate": "mutation($id:String!,$in:IssueUpdateInput!){issueUpdate(id:$id,input:$in){success}}",
    "issueBatchUpdate": "mutation($ids:[UUID!]!,$in:IssueUpdateInput!){issueBatchUpdate(ids:$ids,input:$in){success}}",
    "issueArchive": "mutation($id:String!){issueArchive(id:$id){success}}",
    "issueAddLabel": "mutation($id:String!,$l:String!){issueAddLabel(id:$id,labelId:$l){success}}",
    "issueRelationCreate": "mutation($in:IssueRelationCreateInput!){issueRelationCreate(input:$in){success}}",
    "issueSubscribe": "mutation($id:String!,$u:String){issueSubscribe(id:$id,userId:$u){success}}",
    "attachmentLinkURL": "mutation($i:String!,$u:String!){attachmentLinkURL(issueId:$i,url:$u){success}}",
    "projectUpdate": "mutation($id:String!,$in:ProjectUpdateInput!){projectUpdate(id:$id,input:$in){success}}",
    "projectUpdateCreate": "mutation($in:ProjectUpdateCreateInput!){projectUpdateCreate(input:$in){success projectUpdate{id}}}",
    "milestoneUpdate": "mutation($id:String!,$in:ProjectMilestoneUpdateInput!){projectMilestoneUpdate(id:$id,input:$in){success}}",
    "documentCreate": "mutation($in:DocumentCreateInput!){documentCreate(input:$in){success}}",
    "reactionCreate": "mutation($in:ReactionCreateInput!){reactionCreate(input:$in){success}}",
    "commentCreate": "mutation($in:CommentCreateInput!){commentCreate(input:$in){success comment{id}}}",
    "commentUpdate": "mutation($id:String!,$in:CommentUpdateInput!){commentUpdate(id:$id,input:$in){success}}",
}
