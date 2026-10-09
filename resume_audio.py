"""Start Margin; its lifespan restores the saved audio queue and retries."""
import server
import uvicorn

if __name__ == '__main__':
    uvicorn.run(server.app, host='127.0.0.1', port=19483, access_log=False)
