"""Authentication for a hosted Takt.

Office users sign in with their own organisation's Microsoft Entra ID
(OpenID Connect, authorization-code flow). Scanners are paired once by a
supervisor and carry a device token; the worker using one signs in with badge
and PIN. Authentication is off unless Entra is configured, so a local or demo
install keeps working as before.
"""
