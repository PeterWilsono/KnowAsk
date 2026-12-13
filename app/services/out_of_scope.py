"""库外常见对象表：用来识别「用户问的东西，知识库里根本没有」。

用途只有一个：当用户点名问一个库里完全没收录的对象时，能识别出这一点并拒答，
而不是拿别的资料的段落硬凑一个答案——那比说"没找到"危险得多。

表里放的是常见的外部产品 / 服务名。用户上传了同名资料后，只要名字出现在文档名里，
就会自动并入库内集合，这张表不生效。

想扩到自己的领域，直接往这个表里加词即可；留空就等于关闭这道闸门。
"""
KEEP = """
微信
企业微信
钉钉
飞书
腾讯会议
腾讯文档
石墨文档
金山文档
Slack
Teams
Notion
Confluence
Jira
GitLab
GitHub
Salesforce
SAP
金蝶
用友
""".strip().split()


def out_of_scope(query: str, known_products: set[str]) -> str | None:
    """query 里点名的对象，如果不属于库里任何一份文档，返回该名字。"""
    for name in KEEP:
        if name in query and name not in known_products:
            return name
    return None
