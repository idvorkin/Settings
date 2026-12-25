#!/bin/bash
# Container prompt setup script
# This script configures the shell prompt to include the Docker container name

# Check if we're in a Docker container with a name set
if [ -n "$DOCKER_CONTAINER_NAME" ]; then
    # For bash
    if [ -n "$BASH_VERSION" ]; then
        export PS1="🐳[$DOCKER_CONTAINER_NAME] $PS1"
    fi
    
    # For zsh
    if [ -n "$ZSH_VERSION" ]; then
        # Simple prompt prefix for container name
        export PS1="🐳[$DOCKER_CONTAINER_NAME] $PS1"
    fi
    
    # Export for child processes
    export DOCKER_CONTAINER_DISPLAY="🐳 $DOCKER_CONTAINER_NAME"
fi

# Configure git to use GH_TOKEN for GitHub authentication. The helper reads the
# token from the environment when git asks, so it is never written to disk. It goes
# in ~/.gitconfig.local because ~/.gitconfig links to a tracked file in this repo.
if [ -n "$GH_TOKEN" ]; then
    # The last argument: replace our own earlier entry, leave other helpers alone.
    git config --file ~/.gitconfig.local --replace-all credential.https://github.com.helper \
        '!f() { test "$1" = get && echo username=idvorkin-ai-tools && echo "password=$GH_TOKEN"; }; f' \
        GH_TOKEN &&
        echo "Git configured to use GH_TOKEN for GitHub authentication"
fi

# Claude credentials are now mounted directly via Docker volumes
# No need to copy - they persist in the container's home volume