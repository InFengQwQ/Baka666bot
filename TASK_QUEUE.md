### [T1] - [Status: Pending]
- **User Original Prompt**:
> 查看我们的插件中的/rework指令对应的插件。其目前只支持osu/mc两类格式，以及mcz/zip/osz等压缩包，现在我希望根据https://lrfasd.github.io/rmstZ/rmstZ_20221022.html中除了mc/osu以外的所有格式转换方法，将这个网页里的所有其他格式也纳入我们的/rework支持，方式是把其他所有格式都转换成osu mania格式，最终我们将支持osu/mc/其他所有格式，以及mcz/zip/osz(解压后扫描其中的谱面文件时，也不再只扫描mc和osu，而是也支持所有格式)，你明白我的意思了吗，做好这个功能提交之后，需要同时提交到内部rework所属的仓库，和Baka666bot的总仓库。除此之外还有另一个问题，当前大于2张(不包括)谱面被rework的时候，预期应该合并消息，然而现在超过2张图片时也会逐一发送导致刷屏，该Bug也需要修复。最后我是仓库所有者，所以直接在主分支上修改然后快速合并，不必走PR流程。快速完成以上的内容，这些修改不难，不要反复验证。

### [T2] - [Status: Completed]
- **User Original Prompt**:
> User request: fix /rework support and also fix the bug where >2 generated chart images are sent individually instead of as one merged/forward message. Inspect `src/plugins/nonebot-plugin-for-osumania4k/nonebot_plugin_rework/service.py` and relevant tests, reproduce/root-cause the send behavior, then implement the focused fix in service.py and add a regression test in a separate focused test file if practical. Do not edit conversion code. Do not spawn subagents. Report changed paths and verification.
