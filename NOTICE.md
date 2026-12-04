# 第三方组件与来源

本项目的本地数据库只读解密能力基于以下开源项目裁剪、适配：

- **wechatauto-replica**（Apache-2.0）  
  https://github.com/fanyuantaier/wechatauto-replica  
  便携版保留其数据库读取、密钥提取与媒体处理相关代码；上游许可证见 `LICENSE`。

绿色包还包含以下第三方运行组件：

- **Python embeddable**：https://www.python.org/ ，许可证见 `runtime/python/LICENSE.txt`
- **silk-v3-decoder**：https://github.com/kn007/silk-v3-decoder ，用于 SILK 语音解码

本仓库不附带任何用户的微信密钥、账号数据或聊天记录。上述内容只可能在使用者本机运行后生成，并已被 `.gitignore` 排除。
