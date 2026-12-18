"""Grant the dedicated Toolbox service account access only to retail tables."""

import sys

from google.cloud import bigquery

TABLE_ROLES = {
    "sales": "roles/bigquery.dataViewer",
    "customers": "roles/bigquery.dataViewer",
    "support_notes": "roles/bigquery.dataEditor",
}


def grant(project):
    client = bigquery.Client(project=project)
    member = f"serviceAccount:retail-toolbox-sa@{project}.iam.gserviceaccount.com"
    for table, role in TABLE_ROLES.items():
        path = f"{project}.harden_retail.{table}"
        policy = client.get_iam_policy(path)
        if member not in policy[role]:
            policy[role].add(member)
            client.set_iam_policy(path, policy)


if __name__ == "__main__":
    grant(sys.argv[1])
