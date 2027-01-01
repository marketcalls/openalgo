# Version 3.0.0.1 Released

**Date: 2nd January 2027**

**This is a security update for 3.0.0.0. It closes three holes: a replaced API key that kept working in the live feed, an old login that could still get the API key, and a visitor who could pass as another address on a server. It also corrects live prices on Fyers and the trade book on Angel One, and adds SerpApi to the assistant's web search. We recommend it to everyone, and first of all to anyone who runs OpenAlgo on a server.**

This is the first release after 3.0.0.0, with 6 commits since that release, excluding automated frontend build commits and including this release.

**To upgrade**
- **Update as usual, then restart OpenAlgo.** There are no migrations, no new Python packages and no new settings. The web pages come already built.
- **If you replaced your API key because somebody else may have had it**, update and restart. From then on the old key is refused everywhere.
- **Your own programs on the live feed need the new key** after you replace it, for example a Python strategy, Excel or AmiBroker. On Docker and server installs they used to keep running on the old one for up to 10 hours.
- **Reload `/charts` after you replace the key.** Other open pages reconnect by themselves.
- **Check your server if something other than Cloudflare stands in front of nginx**, such as a load balancer or a tunnel in its own container: name it in nginx, or every visitor is seen as that one address. If you set up your own reverse proxy, it must send `X-Real-IP` itself, as the nginx configuration of our install scripts does. See [IP Security](../design/23-ip-security/README.md).

**Security**

- **A replaced API key stops working in the live feed too (#3041)**: on Docker and server installs the live feed kept accepting the old key for up to 10 hours and left its connections open (GHSA-99qw-p3w3-g75w). They are now closed at once. Stops, strategies and Sandbox orders keep their prices: OpenAlgo's own connection signs in again with the new key, with the same short pause as after a broker login.
- **A login from before the daily 3 AM IST expiry no longer gets the API key (#3041)**: a copied old login cookie could still read it, directly or through a broker login (GHSA-w68v-6xcm-mq57).
- **A visitor can no longer pass as another address (#3040)**: on server installs a header sent by the visitor could get past the IP ban list and the webhook IP allowlist, and the login records showed the address it named (GHSA-c33p-3pm9-m7pm). Cloudflare keeps working without a new setting, and so does a tunnel on the same machine as nginx. The limits that stay are in [IP Security](../design/23-ip-security/README.md).

**Brokers and agent**

- **Fyers live prices beside an index (#2932)**: when an index and other symbols were subscribed at the same moment, such as NIFTY with its options, some of the others could stay without any live price while OpenAlgo reported success. They now get their first price and every change after it. Index prices are unchanged.
- **Angel One trade book (#3044)**: every fill showed a quantity of 0, so a program that checks its fills there read them as not filled. The trade book now shows the filled quantity.
- **SerpApi for web search (#3029)**: one more provider for the assistant, with results from Google. Your provider and your keys stay as they are, and SerpApi is not used until you store a key for it.

**Dependencies**

- No dependencies changed.

**Contributors**

- **@marketcalls** - the three security fixes, tests and the release.
- **@rahuldhangar (Rahul Dhangar)** - Fyers live prices beside an index (#2932, reported in #2931).
- **@ilyazub** - SerpApi web search (#3029).
- **@Shreyasss91** - the Angel One trade book (#3044).
- **@Sadhanandhann** and **@patelharsh9044** - found the Fyers fault first (#2274, #2357).
- **@0xluk3 (Lukasz Mikula of Monethic)** - reported the replaced API key and the old login (GHSA-99qw-p3w3-g75w, GHSA-w68v-6xcm-mq57).
- **@VivekVardhanArrabelli (Vivek Vardhan)** - reported the visitor's address (GHSA-c33p-3pm9-m7pm).

**Links**

- Repository: https://github.com/marketcalls/openalgo
- Documentation: https://docs.openalgo.in
- Python SDK: https://pypi.org/project/openalgo/
- Discord: https://www.openalgo.in/discord
- YouTube: https://www.youtube.com/@openalgo
- Issues: https://github.com/marketcalls/openalgo/issues

The full list of changes is in [CHANGELOG.md](../CHANGELOG.md).
