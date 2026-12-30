# QuantLib 1.44 and quantlib-benchmark, with the Boost 1.92.0 headers, built with the Amazon Linux 2023 gcc14
# compilers: BUILD=generic (-O3) or BUILD=tuned TARGET=<cpu> (-O3 -march=<cpu> on x86_64, -O3 -mcpu=<cpu> on arm64).
# The base image is pinned by digest (a multi-architecture index: Docker takes the image of the build host's
# architecture).
ARG BASE_IMAGE=public.ecr.aws/amazonlinux/amazonlinux:2023@sha256:fac8d9a44a3e7aa9bdff0457e32af541b2b317fe9673bf6cca3f0fc61f4670db

FROM ${BASE_IMAGE} AS build
RUN dnf install -y -q gcc14 gcc14-c++ cmake make tar gzip bzip2 findutils && dnf clean all
ARG BUILD
ARG TARGET=""
ENV QL_VERSION=1.44 \
    QL_SHA256=34d7787a367404447f84be6942b19fd091f1e8e45a380d3f153e6cd8c4bb8ad8 \
    BOOST_VERSION=1.92.0 \
    BOOST_SHA256=5c1d40cb8e19adbf740a4ec2da35b3e58f3f5804b1dce44deb53df72193cbc6c
# The canonical record of the source the image is built from (build-images.sh), kept in the build manifest
ARG SOURCE_RECORD
COPY docker/build-quantlib.sh /usr/local/bin/build-quantlib.sh
RUN BUILD=${BUILD} TARGET=${TARGET} SOURCE_RECORD="${SOURCE_RECORD}" bash /usr/local/bin/build-quantlib.sh

FROM ${BASE_IMAGE}
RUN dnf install -y -q libstdc++ python3 util-linux procps-ng && dnf clean all
COPY --from=build /opt/quantlib /opt/quantlib
COPY docker/run-benchmark.sh /usr/local/bin/run-benchmark.sh
# every library the benchmark links must resolve in this stage, and ldd itself must succeed
RUN libs=$(ldd /opt/quantlib/bin/quantlib-benchmark) && ! printf '%s\n' "$libs" | grep 'not found'
ENV PATH=/opt/quantlib/bin:${PATH}
ENTRYPOINT ["/usr/local/bin/run-benchmark.sh"]
