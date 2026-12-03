"""Vendored from Mandred009/Cosmo_Small_WAM (MIT), for checkpoint-compatible inference."""

+# Class for the VAE model

import torch
import torch.nn as nn

class Sampling(nn.Module):
    def forward(self, z_mean:torch.tensor, z_log_var:torch.tensor):
        # Reparameterization trick to allow gradients to flow
        epsilon = torch.randn_like(z_mean)
        return z_mean + torch.exp(0.5*z_log_var) * epsilon
        

class ResBlock(nn.Module):
    """Two 3x3 convolutions with a skip connection; keeps channels and resolution."""
    def __init__(self, channels:int):
        super().__init__()
        self.block = nn.Sequential(
            nn.ReLU(),
            nn.Conv2d(channels, channels, kernel_size=3, padding=1),
            nn.ReLU(),
            nn.Conv2d(channels, channels, kernel_size=3, padding=1)
        )

    def forward(self, x):
        return x + self.block(x)

# width=32, res_blocks=0 is the original architecture (exp001-exp006), with the same weight names.
class Encoder(nn.Module):
    def __init__(self, depth:int, input_size:int, embed_dim:int, activation:str='relu',
                 width:int=32, res_blocks:int=0):
        super().__init__()
        self.model = nn.Sequential()

        self.model.append(nn.Conv2d(3,width,kernel_size=3,stride=2,padding=1))
        self.model.append(nn.ReLU())
        curr_filter = width
        for _ in range(res_blocks):
            self.model.append(ResBlock(curr_filter))
        for i in range(0, depth-1):
            self.model.append(nn.Conv2d(curr_filter, curr_filter+width, kernel_size=3, stride=2, padding=1))
            if activation=='relu': 
                self.model.append(nn.ReLU())
            curr_filter+=width
            for _ in range(res_blocks):
                self.model.append(ResBlock(curr_filter))

        # Keep the spatial grid; embed_dim is the number of latent channels.
        self.mean = nn.Conv2d(curr_filter, embed_dim, kernel_size=1)
        self.log_var = nn.Conv2d(curr_filter, embed_dim, kernel_size=1)

        self.sampling = Sampling()

    def forward(self, x):
        x = self.model(x)
        z_mean = self.mean(x)
        z_log_var = self.log_var(x)
        z = self.sampling(z_mean, z_log_var)

        return z_mean, z_log_var,z

class Decoder(nn.Module):
    def __init__(self, depth:int, input_size:int, embed_dim:int, activation:str='relu',
                 width:int=32, res_blocks:int=0):
        super().__init__()
        self.model = nn.Sequential()
        curr_filter = width * depth
        feature_size = (input_size + 2**depth - 1) // 2**depth

        self.model.append(nn.Conv2d(embed_dim, curr_filter, kernel_size=1))
        if activation=='relu':
            self.model.append(nn.ReLU())

        for i in range(depth-1, -1, -1):
            for _ in range(res_blocks):
                self.model.append(ResBlock(curr_filter))
            next_filter = width * i if i > 0 else 3
            output_size = (input_size + 2**i - 1) // 2**i
            output_padding = output_size - (2 * feature_size - 1)
            self.model.append(nn.ConvTranspose2d(curr_filter, next_filter, kernel_size=3,
                                                stride=2, padding=1, output_padding=output_padding))
            if i > 0 and activation=='relu':
                self.model.append(nn.ReLU())
            curr_filter = next_filter
            feature_size = output_size

    def forward(self, z):
        return self.model(z)

class VAE(nn.Module):
    def __init__(self, encoder:nn.Module, decoder:nn.Module):
        super().__init__()
        self.encoder = encoder
        self.decoder = decoder

    def kl_loss(self, mu, logvar):
        # Sum over channels and spatial locations, then average over the batch.
        KLD = -0.5 * (1 + logvar - mu.pow(2) - logvar.exp()).flatten(1).sum(dim=1)
        return KLD.mean()

    def reconstruction_loss(self, img, img_reconstructed):
        mse = nn.MSELoss()
        return mse(img, img_reconstructed)
    
    def forward(self, x):
        z_mean, z_log_var, z = self.encoder(x)
        reconstructed_img = self.decoder(z)

        return z_mean, z_log_var, reconstructed_img

def build_vae(model_config):
    """Build a VAE from the vae.model section of a config (or a checkpoint's copy of it)."""
    args = (model_config['depth'], model_config['image_size'],
            model_config['latent_dim'], model_config['activation'])
    kwargs = {'width': model_config.get('width', 32), 'res_blocks': model_config.get('res_blocks', 0)}
    return VAE(Encoder(*args, **kwargs), Decoder(*args, **kwargs))


