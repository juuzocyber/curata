# Python dependency notices

Curata's Linux build pins 23 Python packages for each supported CPU architecture. This index follows the versions in the [release lock](../dashboard/requirements-release.txt). The installed packages carry their own terms. Keep their original notices, including notices for code compiled into the wheels, with the installation. Curata's MIT license applies to Curata's original code only.

| Package | Version | License information from package or source | Notice files |
| --- | --- | --- | --- |
| [anyio](https://pypi.org/project/anyio/4.16.0/) | 4.16.0 | MIT | LICENSE |
| [cffi](https://pypi.org/project/cffi/2.1.1/) | 2.1.1 | MIT-0 | LICENSE |
| [click](https://pypi.org/project/click/8.5.1/) | 8.5.1 | BSD-3-Clause | LICENSE.txt |
| [cryptography](https://pypi.org/project/cryptography/50.0.2/) | 50.0.2 | Apache-2.0 OR BSD-3-Clause | LICENSE, LICENSE.APACHE, LICENSE.BSD |
| [filelock](https://pypi.org/project/filelock/4.5.3/) | 4.5.3 | MIT | LICENSE |
| [flatbuffers](https://pypi.org/project/flatbuffers/26.12.11/) | 26.12.11 | Apache 2.0 | LICENSE |
| [fsspec](https://pypi.org/project/fsspec/2026.9.0/) | 2026.9.0 | BSD-3-Clause | LICENSE |
| [h11](https://pypi.org/project/h11/0.16.0/) | 0.16.0 | MIT | LICENSE.txt |
| [hf-xet](https://pypi.org/project/hf-xet/1.8.2/) | 1.8.2 | Apache-2.0 | LICENSE |
| [httpcore2](https://pypi.org/project/httpcore2/2.18.1/) | 2.18.1 | BSD-3-Clause | LICENSE.md |
| [httpx2](https://pypi.org/project/httpx2/2.18.1/) | 2.18.1 | BSD-3-Clause | LICENSE.md |
| [huggingface-hub](https://pypi.org/project/huggingface-hub/2.7.0/) | 2.7.0 | Apache-2.0 | LICENSE |
| [idna](https://pypi.org/project/idna/3.22/) | 3.22 | BSD-3-Clause | LICENSE.md |
| [numpy](https://pypi.org/project/numpy/2.5.5/) | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | Distribution license and bundled project notices |
| [onnxruntime](https://pypi.org/project/onnxruntime/1.32.0/) | 1.32.0 | MIT License | LICENSE and ThirdPartyNotices.txt in onnxruntime |
| [packaging](https://pypi.org/project/packaging/26.4/) | 26.4 | Apache-2.0 OR BSD-2-Clause | LICENSE, LICENSE.APACHE, LICENSE.BSD |
| [protobuf](https://pypi.org/project/protobuf/7.37.0/) | 7.37.0 | BSD-3-Clause | LICENSE |
| [pycparser](https://pypi.org/project/pycparser/3.12/) | 3.12 | BSD-3-Clause | LICENSE |
| [pyyaml](https://pypi.org/project/pyyaml/6.0.4/) | 6.0.4 | MIT | LICENSE |
| [tokenizers](https://pypi.org/project/tokenizers/0.23.3/) | 0.23.3 | Apache-2.0 | [Source license](tokenizers-LICENSE.txt) |
| [tqdm](https://pypi.org/project/tqdm/4.70.1/) | 4.70.1 | MPL-2.0 AND MIT | LICENCE |
| [truststore](https://pypi.org/project/truststore/0.10.5/) | 0.10.5 | MIT | LICENSE |
| [typing-extensions](https://pypi.org/project/typing-extensions/4.16.0/) | 4.16.0 | PSF-2.0 | LICENSE |

The same release versions are used for Linux AMD64 and ARM64. For installed distribution metadata, run `python -m pip show -f PACKAGE` in the image with the appropriate package name. Look in its `.dist-info` directory and the installed package itself. Read the actual notices for the covered files, exceptions, optional terms and bundled native libraries.

Both Tokenizers wheels lack a packaged license file. The [included license](tokenizers-LICENSE.txt) comes from `tokenizers-0.23.3/tokenizers/LICENSE` in the [matching source distribution](https://pypi.org/project/tokenizers/0.23.3/#files). The source archive SHA-256 is `cded33237c77caeef62944d32aa9a7ef42bdce2b3497e18d137e072a8c4be438`. Its Rust manifest identifies Apache-2.0.

This index covers the Python lock. Retain the Python interpreter and operating system notices from the pinned base image. A release still requires inspection of the installed files, native components and base image on each supported architecture. The [provider, asset and data notices](NOTICES.md) cover separate material.
